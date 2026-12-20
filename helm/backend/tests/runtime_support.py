"""运行隔离的服务子进程。HTTP 替身和数据库仅供本次测试使用。"""
import contextlib
import copy
import http.client
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = json.loads((ROOT / "specs/001-workflow-execution/fixtures/cases.json").read_text())["cases"]
CASES = {c["id"]: c for c in FIXTURES}
FIXTURE_KEY = "fixture-only-model-token"
TERMINAL = {"failed", "succeeded", "cancelled"}


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def await_value(read, predicate, timeout=10):
    end = time.monotonic() + timeout
    while True:
        value = read()
        if predicate(value):
            return value
        if time.monotonic() > end:
            raise AssertionError("等待状态超时 " + str(value)[:500])
        time.sleep(.015)


class Mock:
    def __init__(self,tls=None):
        outer = self
        self.posts = []
        self.delay = 0
        self.status = 200
        self.body = None
        self.text = "替身正文"
        self.return_tier = None
        self.hold = None
        self.truncate = False

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.posts.append((self.path, data, self.headers.get("Authorization")))
                status, delay, hold, cutoff = outer.status, outer.delay, outer.hold, outer.truncate
                body = outer.body
                if body is None:
                    body = {"id":"fixture-completion", "model":data["model"],
                            "choices":[{"finish_reason":"stop","message":{"role":"assistant","content":outer.text}}],
                            "usage":{"prompt_tokens":3,"completion_tokens":4,"total_tokens":7}}
                    if outer.return_tier:
                        body["service_tier"] = outer.return_tier
                if hold:
                    hold.wait(8)
                if delay:
                    time.sleep(delay)
                payload = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
                self.send_response(status)
                self.send_header("Content-Type","application/json")
                self.send_header("X-Request-ID","undocumented-fixture-id")
                if status == 302:
                    self.send_header("Location","/redirect-target")
                self.send_header("Content-Length",str(len(payload) + (500 if cutoff else 0)))
                self.end_headers()
                with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                    self.wfile.write(payload)

        self.server = ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.scheme="https" if tls else "http"
        if tls:
            import ssl
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(*tls)
            self.server.socket=ctx.wrap_socket(self.server.socket,server_side=True)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self):
        return self.scheme+"://127.0.0.1:" + str(self.server.server_port)

    def close(self):
        if self.hold:
            self.hold.set()
        self.server.shutdown()
        self.server.server_close()


class Runtime:
    def __init__(self, binary, mock=None):
        self.tmp = tempfile.TemporaryDirectory(prefix="model-ui-qa-")
        self.dir = Path(self.tmp.name)
        self.binary = str(Path(binary).resolve())
        self.port = free_port()
        self.origin = f"http://127.0.0.1:{self.port}"
        self.mock = mock
        self.extra_env={}
        self.process = None
        self.log = self.dir / "service.log"
        profile=json.loads((ROOT/"deploy/model.example.json").read_text())
        # 测试模型名用于覆盖客户端的能力分支。公开模板中只保留待填写的名称。
        profile["default_model"]="deepseek/deepseek-flash"
        profile["providers"]["deepseek"]["models"]=["deepseek-flash","deepseek-v4-pro"]
        profile["providers"]["openai"]["models"]=["gpt-6.2-sol","gpt-6.2-astra"]
        for key,p in profile["providers"].items():
            p["proxy_url"]=None
            p["api_key"]=""
            if mock:
                p["base_url"]=mock.url+"/"+key
                p["api_key"]=FIXTURE_KEY+"-"+key
        self.write_config(profile)

    def write_config(self, profile):
        f=self.dir/"model.json"
        f.write_text(json.dumps(profile))
        f.chmod(0o600)

    def start(self, barrier=None, timing=False):
        env={k:v for k,v in os.environ.items() if not k.startswith(("MODEL_UI_","OPENAI_","DEEPSEEK_","AZURE_OPENAI_"))
             and k.upper() not in {"HTTP_PROXY","HTTPS_PROXY","ALL_PROXY","JAVA_TOOL_OPTIONS","JDK_JAVA_OPTIONS","_JAVA_OPTIONS"}}
        env.update(MODEL_UI_DATA_DIR=str(self.dir),MODEL_UI_BIND=f"127.0.0.1:{self.port}")
        if self.mock is not None:
            env["MODEL_UI_TEST_MODEL_ORIGIN"]=self.mock.url
        env.update(self.extra_env)
        if barrier:
            env["MODEL_UI_TEST_BARRIER"]=barrier
        if timing:
            env["MODEL_UI_TEST_TIMING"]="1"
        (self.dir/"barrier-reached").unlink(missing_ok=True)
        with self.log.open("ab") as log:
            self.process=subprocess.Popen([self.binary],env=env,stdout=log,stderr=log)
        def ready():
            if self.process.poll() is not None:
                raise AssertionError(self.log.read_text()[-600:])
            try:
                return self.api("GET","/health")[0]
            except (OSError,http.client.HTTPException):
                return 0
        await_value(ready,lambda status:status==200,timeout=getattr(self,'startup_timeout',10))

    def end(self, crash=False):
        if self.process and self.process.poll() is None:
            (self.process.kill if crash else self.process.terminate)()
            self.process.wait(timeout=10)
        self.process=None

    def close(self):
        self.end()
        assert FIXTURE_KEY not in self.log.read_text()
        db_file=self.dir/"workflows.sqlite3"
        if db_file.exists():
            with contextlib.closing(sqlite3.connect(db_file)) as db:
                assert all(FIXTURE_KEY not in line for line in db.iterdump())
        self.tmp.cleanup()

    def raw(self,method,path,body=None,headers=None):
        conn=http.client.HTTPConnection("127.0.0.1",self.port,timeout=15)
        try:
            conn.request(method,"/api/model-ui/v1"+path,body=body,headers=headers or {})
            r=conn.getresponse()
            return r.status,dict((k.lower(),v) for k,v in r.getheaders()),r.read()
        finally:
            conn.close()

    def api(self,method,path,body=None,key=None):
        headers={"Origin":self.origin,"Content-Type":"application/json"}
        if key:
            headers["Idempotency-Key"]=key
        data=json.dumps(body,ensure_ascii=False).encode() if body is not None else None
        status,_,result=self.raw(method,path,data,headers)
        assert FIXTURE_KEY.encode() not in result
        return status,json.loads(result) if result else None

    def submit(self,request,key=None):
        return self.api("POST","/runs",request,key or str(uuid.uuid4()))

    def create(self,request):
        status,r=self.submit(request)
        assert status==202,(status,r)
        return r["runId"]

    def snap(self,id):
        status,r=self.api("GET",f"/runs/{id}")
        assert status==200,(status,r)
        return r

    def wait(self,id,states=TERMINAL):
        return await_value(lambda:self.snap(id),lambda s:s["run"]["status"] in states)

    def decide(self,id,a,decision):
        return self.api("POST",f"/runs/{id}/approvals/{a}/decision",{"decision":decision})

    def node(self,id,n):
        s,detail=self.api("GET",f"/runs/{id}/nodes/{n}")
        assert s==200
        return detail

    def sql(self,query,args=()):
        with contextlib.closing(sqlite3.connect(self.dir/"workflows.sqlite3")) as db:
            return db.execute(query,args).fetchall()


def request_of(id="minimal"):
    return copy.deepcopy(CASES[id]["request"])


def human_graph():
    r=request_of()
    r["graph"]["nodes"][1].update(type="human",config={"message":"复核 {{text}}"})
    return r

def model_graph(provider="openai",model="gpt-6.2-sol",effort=None,fast=False,format="plain"):
    r=request_of()
    node=r["graph"]["nodes"][1]
    node.update(type="llm",config={"modelId":provider+"/"+model,"format":format,"template":"收到 {{question}}","instruction":"请回答"})
    if effort is not None:
        node["config"]["reasoningEffort"]=effort
    if fast:
        node["config"]["fastMode"]=True
    return r


def prepare_encoder(rt):
    root=rt.dir/"encoder";(root/"python/bin").mkdir(parents=True);(root/"python/bin/python").symlink_to(sys.executable)
    (root/"encode.py").write_text('''import base64,json,struct,sys,time
from pathlib import Path
root=Path(__file__).parent
texts=json.load(sys.stdin)
(root/"recall-ready").touch()
if (root/"gate").exists():
 for _ in range(180):
  if (root/"intent-ready").exists(): break
  time.sleep(.015)
 else: raise RuntimeError("意图识别未并行启动")
if (root/"delay-recall").exists(): time.sleep(.45)
print(json.dumps([base64.b64encode(struct.pack("<512f",1,*([0]*511))).decode() for t in texts]))
''')
    (root/"model").mkdir();(root/"model/model.onnx").touch()
    rt.extra_env["MODEL_UI_KNOWLEDGE_RUNTIME"]=str(root)
    return root

def graph(name,result):
    return {"name":name,"version":1,"nodes":[{"id":"in","name":"输入","type":"start","x":0,"y":0,"config":{}},{"id":"out","name":"答复","type":"end","x":220,"y":0,"config":{"template":result}}],"edges":[{"id":"a","from":"in","port":"next","to":"out"}]}

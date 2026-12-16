"""为浏览器验收提供独立运行库、计数替身及同源画布。"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import contextlib
import http.client
import json
import mimetypes
import os
from pathlib import Path
import signal
import sys
from urllib.parse import urlsplit
from runtime_support import ROOT, Runtime, Mock

frontend=ROOT.parent/"frontend"
if "--team-experiment" in sys.argv:
    from quality_support import Lab
    from quality_us7 import create
    if "--team" not in sys.argv: raise ValueError("需要隔离团队夹具")
    lab=Lab()
    lab.__enter__()
    try:
        exp,_=create(lab,"user_hash",[{"targetBps":100},{"targetBps":10000}])
        experiment={"agentId":lab.agent,"experimentId":exp}
    except Exception:
        lab.__exit__(None,None,None)
        raise
    lab.rt.end()
    mock=lab.model
elif "--authoring" in sys.argv:
    from authoring_fixture import AuthoringFixture
    mock=AuthoringFixture()
elif "--agent" in sys.argv:
    from agent_workspace import Models
    mock=Models()
else:
    mock=Mock()
mock.delay=.32
runtime=lab.rt if "--team-experiment" in sys.argv else Runtime(sys.argv[1],mock)
if "--team" in sys.argv:
    # 固定口令仅供隔离夹具，凭据不会进入真实运行库。
    bootstrap=runtime.dir/"fixture-team-bootstrap"
    bootstrap.write_text("fixture-only-local-team-browser-013-abcdef")
    bootstrap.chmod(0o600)
    runtime.extra_env["MODEL_UI_TEAM_BOOTSTRAP_FILE"]=str(bootstrap)
if "--catalog-journey" in sys.argv:
    assert "--agent" in sys.argv
    from knowledge_vector_scale import ENCODER
    runtime.extra_env["MODEL_UI_KNOWLEDGE_RUNTIME"]=str(ENCODER)
runtime.start(timing=True)

if "--catalog-journey" in sys.argv:
    from catalog_journey_fixture import populate
    try: journey=populate(runtime)
    except Exception:
        runtime.close();mock.close()
        raise
elif "--pickers" in sys.argv:
    from catalog_picker_fixture import populate
    populate(runtime)
    if "--mysql-catalog" in sys.argv:
        from catalog_scale_snapshot import snapshot
        from mysql_support import enable
        source=runtime.dir/"catalog-scale.sqlite"
        try:
            snapshot(runtime,source)
            enable(runtime,source)
            runtime.start()
        except Exception:
            runtime.close();mock.close()
            raise
elif "--directory" in sys.argv:
    from catalog_fixture import populate
    populate(runtime)
elif "--catalog" in sys.argv:
    from types import SimpleNamespace
    from catalog_acceptance import seed_directory
    from knowledge_paging import seed
    seed_directory(runtime)
    response,library=runtime.api("POST","/knowledge-bases",{"name":"售后规则"})
    assert response==201
    seed(SimpleNamespace(rt=runtime),library["id"])


class Hub(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.1"
    def log_message(self,*_): pass
    def reply(self,status,payload,kind):
        self.send_response(status)
        self.send_header("Content-Type",kind)
        if getattr(self,"test_cookie",None):
            self.send_header("Set-Cookie",self.test_cookie)
            self.test_cookie=None
        self.send_header("Content-Length",str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)
    def do_POST(self):self.proxy()
    def do_PUT(self):self.proxy()
    def do_PATCH(self):self.proxy()
    def do_DELETE(self):self.proxy()
    def do_GET(self):
        path=urlsplit(self.path).path
        if path.startswith("/api/"):return self.proxy()
        if path=="/fixture/catalog-journey" and "--catalog-journey" in sys.argv:
            return self.reply(200,json.dumps(journey,ensure_ascii=False).encode(),"application/json")
        if path=="/fixture/team-experiment" and "--team-experiment" in sys.argv:
            return self.reply(200,json.dumps(experiment).encode(),"application/json")
        if path=="/fixture/refund":
            return self.reply(200,(ROOT/"tests/fixtures/wire-lab-refund.json").read_bytes(),"application/json")
        if path=="/fixture/counts" and "--authoring" in sys.argv:
            return self.reply(200,json.dumps({"model":len(mock.rounds),"tools":len(mock.calls)}).encode(),"application/json")
        if path=="/fixture/authoring" and "--authoring" in sys.argv:
            return self.reply(200,json.dumps({"endpoint":mock.url+"/mcp"}).encode(),"application/json")
        if path=="/fixture/commits":
            return self.reply(200,(runtime.dir/"commits.tsv").read_bytes(),"text/plain")
        if path=="/":return self.reply(200,b'<link rel="icon" href="data:,"><a href="/practice/model-ui/">Model UI</a>',"text/html")
        name=path.removeprefix("/practice/model-ui/") or "index.html"
        if "/" in name or name in (".","..") or not (frontend/name).is_file():return self.reply(404,b"","text/plain")
        self.reply(200,(frontend/name).read_bytes(),mimetypes.guess_type(name)[0] or "application/octet-stream")
    def proxy(self):
        conn=http.client.HTTPConnection("127.0.0.1",runtime.port,timeout=12)
        try:
            data=self.rfile.read(int(self.headers.get("Content-Length",0)))
            headers={k:v for k,v in self.headers.items() if k.lower() in {"content-type","cookie","last-event-id","idempotency-key","x-preflight","x-external-consent"}}
            if self.headers.get("Origin")==f"http://127.0.0.1:{self.server.server_port}":
                headers["Origin"]=runtime.origin
            conn.request(self.command,self.path,body=data if self.command in ("POST","PUT","PATCH","DELETE") else None,headers=headers)
            r=conn.getresponse()
            self.test_cookie=r.getheader("set-cookie")
            if not r.getheader("content-type","").startswith("text/event-stream"):
                return self.reply(r.status,r.read(),r.getheader("content-type","application/json"))
            self.send_response(r.status);self.send_header("Content-Type","text/event-stream");self.send_header("Connection","close");self.end_headers();self.close_connection=True
            while line:=r.readline():
                self.wfile.write(line);self.wfile.flush()
        except (BrokenPipeError,ConnectionResetError,TimeoutError):pass
        finally:conn.close()

server=ThreadingHTTPServer(("127.0.0.1",0),Hub)
signal.signal(signal.SIGTERM,lambda *_:sys.exit(0))
try:
    print(json.dumps({"port":server.server_port}),flush=True)
    server.serve_forever()
finally:
    server.server_close();runtime.close();mock.close()

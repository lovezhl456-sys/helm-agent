"""012 AC-007。模拟站点、签名、私有 CA 仅在一次性、无网络的 Linux 容器内生效。"""
from collections import Counter
import datetime
import hashlib
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import select
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import uuid

A = "https://127.0.0.1:18101"
B = "https://127.0.0.1:18102"
BAD = "https://127.0.0.1:18103"
DENIED = "https://127.0.0.1:18104"
PROXY = "http://127.0.0.1:18105"
COUNTS = Counter()
UID = lambda: str(uuid.uuid4())


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, code, value=None):
        raw=json.dumps(value).encode() if value is not None else b""
        self.send_response(code)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def auth(self, label, key):
        token="Bearer "+KEYS[key] if key else None
        if self.headers.get("Authorization")!=token:
            COUNTS["wrongCredential"]+=1
            self.reply(401,{})
            return False
        COUNTS[label]+=1
        return True

    def do_GET(self):
        name=self.path.strip("/")
        key={"old":"v1","new":"v2","anonymous":None,"blocked":"v1"}[name]
        if self.auth("api."+name,key):
            self.reply(200,dict(state=name,echo=self.headers.get("Authorization")))

    def do_POST(self):
        data=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path.startswith("/mcp/"):
            which=self.path.split("/")[-1]
            method=data["method"]
            key={"old":"tool1","new":"tool2","anonymous":None}[which]
            if not self.auth("mcp."+which+"."+method,key):return
            if method=="initialize":
                result=dict(protocolVersion="2025-11-25",capabilities=dict(tools={}),serverInfo=dict(name="测试",version="1"))
            elif method=="notifications/initialized":
                return self.reply(202)
            elif method=="tools/list":
                result=dict(tools=[dict(name="echo",description="测试回显",
                    inputSchema={"type":"object","properties":{"text":{"type":"string"}},"required":["text"]})])
            elif method=="tools/call":
                result=dict(content=[dict(type="text",text="回执 "+which+" "+data["params"]["arguments"]["text"])])
            else:
                return self.reply(400)
            return self.reply(200,dict(jsonrpc="2.0",id=data["id"],result=result))
        provider=self.path.split("/")[1]
        if not self.auth("model."+provider,provider):return
        messages=data["messages"]
        choice="stop"
        message=dict(role="assistant",content="收到")
        if "回归评测" in messages[0]["content"]:
            message["content"]=json.dumps({"scores":[dict(itemId="refund",status="pass",reason="核对隔离回执")]})
        elif "候选意图" in messages[0]["content"]:
            message["content"]=json.dumps({"intent":"exchange"})
        elif data.get("tools") and messages[-1]["role"]!="tool":
            choice="tool_calls"
            message.update(content=None,reasoning_content="fixture",tool_calls=[
                dict(id=UID(),type="function",function={"name":data["tools"][0]["function"]["name"],
                    "arguments":json.dumps({"text":"换货"})})])
        self.reply(200,dict(id=UID(),model=data["model"],choices=[dict(finish_reason=choice,message=message)],
                            usage=dict(prompt_tokens=3,completion_tokens=1,total_tokens=4)))


class Tunnel(Handler):
    def do_CONNECT(self):
        if self.path!="127.0.0.1:18101":
            COUNTS["badTunnel"]+=1
            return self.reply(403)
        with socket.create_connection(("127.0.0.1",18101),timeout=3) as target:
            COUNTS["proxyConnect"]+=1
            self.send_response(200,"Connection Established")
            self.end_headers()
            while True:
                live,_,_=select.select((target,self.connection),[],[],4)
                if not live:return
                for source in live:
                    data=source.recv(32768)
                    if not data:return
                    (target if source is self.connection else self.connection).sendall(data)


def private(name,data):
    path=Path("/tmp")/name
    path.write_text(data)
    path.chmod(0o600)
    return path


def configure():
    os.umask(0o077)
    private("sources.json",json.dumps({"fixture":dict(key=KEYS["signature"],agents=["*"],operations=[2])}))
    private("trusted.pem",TLS["ca"])
    for port in range(18101,18106):
        server=ThreadingHTTPServer(("127.0.0.1",port),Tunnel if port==18105 else Handler)
        if port!=18105:
            context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            variant="untrusted" if port==18103 else "valid"
            context.load_cert_chain(private("server.pem",TLS[variant][0]),private("server.key",TLS[variant][1]))
            server.socket=context.wrap_socket(server.socket,server_side=True)
        threading.Thread(target=server.serve_forever,daemon=True).start()
    models()


def models(deep=A, proxy=PROXY):
    providers=dict(
        deepseek=dict(base_url=deep+"/deepseek",proxy_url=None,api_key=KEYS["deepseek"],models=["deepseek-flash"],json_mode=True),
        openai=dict(base_url=A+"/openai",proxy_url=proxy,api_key=KEYS["openai"],models=["gpt-6.2-sol"]))
    private("models.json",json.dumps(dict(default_model="deepseek/deepseek-flash",providers=providers)))


def call(path,data=None,status=(200,201,202),method=None,signed=None):
    conn=http.client.HTTPConnection("127.0.0.1",18080,timeout=20)
    method=method or ("GET" if data is None else "POST")
    raw=json.dumps(data,ensure_ascii=False).encode() if data is not None else None
    key=UID()
    full="/api/model-ui/v1"+path
    headers={"Content-Type":"application/json","Idempotency-Key":key,"Origin":"http://127.0.0.1:18080"}
    if signed is not None:
        when=str(int(time.time()))
        text="\n".join([method,full,"fixture",when,key,hashlib.sha256(raw).hexdigest()]).encode()
        signature=hmac.new((KEYS["signature"] if signed else "invalid").encode(),text,hashlib.sha256).hexdigest()
        headers.update({"X-Quality-Source":"fixture","X-Quality-Signature":signature,"X-Quality-Timestamp":when})
    try:
        conn.request(method,full,raw,headers)
        response=conn.getresponse()
        body=response.read()
        assert all(v.encode() not in body for v in KEYS.values()),"回执泄露凭据"
        assert response.status in status,(path,response.status,body[:180])
        return json.loads(body)
    finally:
        conn.close()


def graph(kind,config,answer="{{text}}"):
    return dict(name="凭据绑定",version=1,nodes=[
        dict(id="s",type="start",name="输入",x=0,y=0,config={}),
        dict(id="n",type=kind,name="处理",x=200,y=0,config=config),
        dict(id="z",type="end",name="答复",x=400,y=0,config=dict(template=answer))],
        edges=[dict(id=a+b,port="next",to=b,**{"from":a}) for a,b in [("s","n"),("n","z")]])


def wait(key):
    end=time.monotonic()+35
    while time.monotonic()<end:
        report=call("/runs/"+key)
        if report["run"]["status"] in {"succeeded","failed","cancelled"}:
            return report
        time.sleep(.08)
    raise TimeoutError("隔离请求未结束")


def model(provider,ok=True,tools=None):
    label="deepseek-flash" if provider=="deepseek" else "gpt-6.2-sol"
    cfg=dict(modelId=provider+"/"+label,format="plain",template="收到 {{question}}",instruction="请回答")
    if tools:
        cfg["mcpTools"]=tools
    key=call("/runs",dict(graph=graph("llm",cfg),input="测试"))["runId"]
    result=wait(key)
    assert result["run"]["status"]==("succeeded" if ok else "failed"),str(result.get("error"))[:200]
    return key


def trial():
    configure()
    end=time.monotonic()+35
    while time.monotonic()<end:
        try:
            call("/health")
            break
        except OSError:
            time.sleep(.15)
    model("deepseek")
    assert COUNTS["model.deepseek"]==1 and not COUNTS["proxyConnect"]
    model("openai")
    assert COUNTS["model.openai"]==1 and COUNTS["proxyConnect"]==1
    accepted=COUNTS.copy()
    models(BAD)
    model("deepseek",False)
    models(DENIED)
    model("deepseek",False)
    models(proxy="http://127.0.0.1:18106")
    model("openai",False)
    assert COUNTS==accepted
    models()

    def definition(origin,route,auth="bearer"):
        return dict(name="核验",url=origin+"/"+route,method="GET",timeoutMs=3000,auth=dict(mode=auth),
                    inputs=[],outputs=[dict(name="state",type="string",path="/state")])
    def add(target):
        return call("/http-apis",dict(id=UID(),definition=target))
    def debug(item):
        return call("/http-apis/"+item["id"]+"/debug",dict(revision=item["revision"],values={}))
    asset=call("/http-apis",dict(id=UID(),definition=definition(A,"old"),secret=KEYS["v1"]))
    asset_path="/http-apis/"+asset["id"]
    assert debug(asset)["mapped"]["state"]=="old"
    assert debug(add(definition(A,"anonymous","none")))["mapped"]["state"]=="anonymous"
    refused=debug(add(definition("http://host.docker.internal:18080","anonymous","none")))
    assert refused["delivery"]=="notSent" and refused["error"]["code"]=="OUTBOUND_DENIED"
    old=dict(name="工具",endpoint=A+"/mcp/old",tools=[],token=KEYS["tool1"])
    old["tools"]=call("/mcp/discover",old)["tools"]
    svc=call("/mcp/servers",old)
    assert svc["authenticated"]
    anonymous=dict(name="无认证",endpoint=A+"/mcp/anonymous",tools=[],token="")
    anonymous["tools"]=call("/mcp/discover",anonymous)["tools"]
    free=call("/mcp/servers",anonymous)
    assert not free["authenticated"]
    model("deepseek",tools=[free["id"]+"/echo"])
    assert COUNTS["mcp.anonymous.tools/call"]==1

    flow=call("/workflows",dict(graph=graph("api",dict(apiId=asset["id"],bindings={}),"{{apiResult.state}}")))
    agent=call("/agents",dict(id=UID(),config=dict(name="换货助手",persona="使用绑定内容回答。",opening="您好",
        tools=[svc["id"]+"/echo"],flows=[dict(workflowId=flow["id"],intent="exchange",priority=5,description="换货")])) )
    path="/quality/agents/"+agent["id"]
    release=call(path+"/releases")
    command={k:release[k] for k in ("agentRevision","workflowRevision","dependencyDigest")}
    registered=call(path+"/releases",dict(command,reason="隔离验收"))
    assert registered["releaseId"]
    update=dict(definition=definition(B,"new"),revision=1)
    call(asset_path,update,(400,),method="PUT")
    assert not COUNTS["api.new"]
    new=call(asset_path,dict(update,secret=KEYS["v2"]),method="PUT")
    assert debug(new)["mapped"]["state"]=="new"
    assert call(asset_path+"/versions/1")["url"]==A+"/old"
    assert call(asset_path+"/versions/2")["url"]==B+"/new"
    latest=call("/mcp/servers/"+svc["id"],dict(svc,endpoint=B+"/mcp/new",token=KEYS["tool2"]),method="PUT")
    model("deepseek",tools=[latest["id"]+"/echo"])
    assert COUNTS["mcp.new.tools/call"]==1
    assert not COUNTS["mcp.old.tools/call"]
    def signed_turn(valid):
        stamp=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00","Z")
        payload=dict(message="请办理换货",turnId=UID(),channel="support",occurredAt=stamp)
        return call(path+"/sessions/"+UID()+"/turns",payload,(200,201,202) if valid else (403,),signed=valid)
    accepted=COUNTS.copy()
    signed_turn(False)
    assert COUNTS==accepted
    rid=signed_turn(True)["runId"]
    result=wait(rid)
    assert result["run"]["status"]=="succeeded",result.get("error")
    assert COUNTS["api.old"]==2 and COUNTS["api.new"]==1
    assert COUNTS["mcp.old.tools/call"]==COUNTS["mcp.new.tools/call"]==1
    assert not COUNTS["wrongCredential"] and not COUNTS["badTunnel"]
    for link in ("/quality/requests/"+rid,"/request-logs/"+rid,"/mcp/servers","/http-apis"):
        call(link)
    # 在这份合成副本制造历史缺口。不能借用当前密钥补齐，也不能把旧凭据带往新来源。
    import sqlite3
    from contextlib import closing
    dbpath="/tmp/helm/workflows.sqlite3"
    with closing(sqlite3.connect(dbpath)) as db:
        assert db.execute("DELETE FROM mcp_server_versions WHERE server_id=? AND revision=1",(svc["id"],)).rowcount==1
        db.commit()
        no_key=wait(signed_turn(True)["runId"])
        assert no_key["run"]["status"]=="failed" and no_key["error"]["code"]=="MCP_CREDENTIAL_GAP",no_key.get("error")
        assert COUNTS["mcp.old.tools/call"]==COUNTS["mcp.new.tools/call"]==1 and not COUNTS["wrongCredential"]
        old_calls=COUNTS["api.old"]
        changed=db.execute("UPDATE http_asset_credentials SET origin=? WHERE id=(SELECT credential FROM http_asset_versions WHERE id=? AND revision=1)",(B,asset["id"]))
        assert changed.rowcount==1
        db.commit()
        wrong_origin=wait(signed_turn(True)["runId"])
        assert wrong_origin["run"]["status"]=="failed" and wrong_origin["error"]["code"]=="API_CREDENTIAL_GAP",wrong_origin.get("error")
        assert COUNTS["api.old"]==old_calls and COUNTS["api.new"]==1 and not COUNTS["wrongCredential"]
    assert call("/runs/"+rid)["run"]["status"]=="succeeded"
    print(json.dumps(dict(tls="private CA",blocked=["wrong CA","denied origin","denied proxy","host gateway","invalid signature"],
                          historical="API v1 + MCP v1",missingMcp="blocked",foreignApiOrigin="blocked",counts=COUNTS),ensure_ascii=False),flush=True)


def certs(folder):
    root=Path(folder)
    args=["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","2","-subj","/CN=Helm isolated fixture"]
    settings=root/"cert.cnf"
    settings.write_text("[req]\ndistinguished_name=dn\nx509_extensions=ext\n[dn]\n[ext]\nsubjectAltName=IP:127.0.0.1\nbasicConstraints=critical,CA:TRUE\n")
    for name in ("valid","untrusted"):
        subprocess.run([*args,"-config",str(settings),"-keyout",str(root/(name+".key")),"-out",str(root/(name+".pem"))],
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
    out={name:[(root/(name+".pem")).read_text(),(root/(name+".key")).read_text()] for name in ("valid","untrusted")}
    out["ca"]=out["valid"][0]
    return out


def scan(image,keys):
    import gzip
    import tarfile
    # 只保存统计量，材料逐块扫描，不把镜像层和历史对象落盘。
    markers=[v.encode() for v in keys.values()]
    size=max(map(len,markers))
    def inspect(stream):
        previous=b""
        while chunk:=stream.read(512*1024):
            data=previous+chunk
            assert not any(m in data for m in markers),"公开材料出现合成凭据"
            previous=data[-size:]
    roots=Path(__file__).resolve().parents[1]
    files=0
    for folder in [roots/"frontend",roots/"backend/specs",roots/"deploy"]:
        for path in folder.rglob("*"):
            if not path.is_symlink() and path.is_file():
                with path.open("rb") as stream:
                    inspect(stream)
                files+=1
    with subprocess.Popen(["git","cat-file","--batch-all-objects","--batch"],cwd=roots,stdout=subprocess.PIPE) as git:
        inspect(git.stdout)
        assert git.wait()==0
    scanned=0
    with subprocess.Popen(["docker","image","save",image],stdout=subprocess.PIPE) as child:
        with tarfile.open(fileobj=child.stdout,mode="r|*") as layers:
            for item in layers:
                if not item.isfile():
                    continue
                with layers.extractfile(item) as stream:
                    magic=stream.peek(4)[:4]
                    if magic.startswith(b"\x1f\x8b"):
                        with gzip.GzipFile(fileobj=stream) as unpacked:
                            inspect(unpacked)
                    elif magic==b"\x28\xb5\x2f\xfd":
                        from compression import zstd
                        with zstd.open(stream,"rb") as unpacked:
                            inspect(unpacked)
                    else:
                        inspect(stream)
                scanned+=1
        assert child.wait()==0 and scanned
    print(json.dumps(dict(gitObjects="all",artifactFiles=files,imageFiles=scanned,detected=0)))


def start(image):
    env={"MODEL_UI_BIND":"127.0.0.1:18080","MODEL_UI_DATA_DIR":"/tmp/helm",
         "MODEL_UI_MODEL_FILE":"/tmp/models.json","MODEL_UI_QUALITY_SOURCES_FILE":"/tmp/sources.json",
         "SSL_CERT_FILE":"/tmp/trusted.pem","MODEL_UI_ALLOWED_ORIGINS":",".join([A,B,BAD,PROXY])}
    args=["docker","run","-d","--rm","--read-only","--network=none",
          "--tmpfs","/tmp:rw,noexec,nodev,nosuid,size=256m,mode=1777","--security-opt=no-new-privileges",
          "--cap-drop=ALL","--cap-add=SETGID","--cap-add=SETUID","--cap-add=SYS_CHROOT"]
    for k,v in env.items():
        args.extend(["-e",k+"="+v])
    container=subprocess.check_output(args+[image],text=True).strip()
    keys={label:secrets.token_hex(30) for label in ("v1","v2","tool1","tool2","signature","openai","deepseek")}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            source="KEYS="+repr(keys)+"\nTLS="+repr(certs(tmp))+"\n"+Path(__file__).read_text()
            done=subprocess.run(["docker","exec","-i","--user","10001:10001",container,"python","-I","-B","-"],
                                 input=source.encode(),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=150)
        logs=subprocess.check_output(["docker","logs",container],stderr=subprocess.STDOUT)
        assert all(key.encode() not in logs+done.stdout for key in keys.values()),"日志或回执泄露凭据"
        print(done.stdout.decode()[-1400:])
        assert done.returncode==0
        scan(image,keys)
    finally:
        subprocess.run(["docker","stop","-t","3",container],check=False,stdout=subprocess.DEVNULL)


if __name__=="__main__":
    if sys.argv[0]=="-":trial()
    elif len(sys.argv)==2:start(sys.argv[1])
    else:raise SystemExit("用法：python3 runtime-egress.py <隔离镜像>")

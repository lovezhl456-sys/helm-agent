"""012 AC-004。Docker 内部网络上的单层入口与双层 8080 入口，不占用宿主任何监听端口。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import http.client
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

PUBLIC="/practice/model-ui/"
PREFIX="/api/model-ui/v1"
uid=lambda:str(uuid.uuid4())


def outer():
    return """
server {
    listen 8080;
    server_name _;
    client_max_body_size 2m;
    location ~ ^/(practice/model-ui(/|$)|api/model-ui/v1/) {
        proxy_pass http://inner:8080;
        proxy_http_version 1.1;
        proxy_set_header Host $http_host;
        proxy_set_header Origin $http_origin;
        proxy_set_header Connection "";
        proxy_set_header Last-Event-ID $http_last_event_id;
        proxy_buffering off;
        proxy_cache off;
        proxy_next_upstream off;
        proxy_read_timeout 180s;
        proxy_pass_header X-Accel-Buffering;
        gzip off;
    }
    location = /neighbor/ { return 200 'neighbor-ok'; }
    location / { return 404; }
}
"""


def check(two_layers):
    target="outer" if two_layers else "127.0.0.1"
    browser="127.0.0.1:8080" if two_layers else "127.0.0.1:18080"

    @contextmanager
    def request(path,method="GET",body=None,extra=None):
        client=http.client.HTTPConnection(target,8080,timeout=21)
        try:
            headers={"Host":browser,"Origin":"http://"+browser,"Content-Type":"application/json",
                     "Idempotency-Key":uid(),**(extra or {})}
            client.request(method,path,body,headers)
            with client.getresponse() as r:
                yield r
        finally:
            client.close()

    def api(url,body=None,expect=(200,201,202)):
        data=json.dumps(body).encode() if body is not None else None
        with request(PREFIX+url,"POST" if data else "GET",data) as r:
            raw=r.read()
            assert r.status in expect,(r.status,url,raw[:180])
            return json.loads(raw)

    def static(path,kind="text/html",expect=200):
        with request(PUBLIC+path) as r:
            value=r.read()
            assert r.status==expect and kind in r.getheader("Content-Type",""),(path,r.status,r.getheader("Content-Type"))
            if expect==200 and kind=="text/html":
                assert b"<html" in value and b"Helm" in value,path
            return value

    with request(PUBLIC[:-1]+"?workflow=preserve&x=2") as r:
        assert r.status==308 and r.getheader("Location")==PUBLIC+"?workflow=preserve&x=2",dict(r.getheaders())
    if two_layers:
        with request("/neighbor/") as r:
            assert r.status==200 and r.read()==b"neighbor-ok"
    for name in ("","index.html","workflows.html","agents.html","logs.html","knowledge.html","quality.html"):
        static(name)
    static("styles.css?revision=1","text/css")
    static("workspace.js","javascript")
    assert json.loads(static("examples/orders/A1024.json","application/json"))["orderId"]=="A1024"
    for path in ("not-present.js","model.json","config/model.json","workflows.sqlite3","../deploy/runtime-entry.py"):
        static(path,expect=404)
    with request(PREFIX+"/health",extra={"Host":"invalid.example:8080"}) as r:
        assert r.status==403
    with request(PREFIX+"/runs","POST",b"{}",{"Origin":"http://invalid.example:8080"}) as r:
        assert r.status==403 and json.loads(r.read())["error"]["code"]=="ORIGIN_DENIED"
    with request(PREFIX+"/runs","POST",b"x"*(1024*1024+1)) as r:
        assert r.status==413 and json.loads(r.read())["error"]["code"]=="LIMIT_EXCEEDED"
    suffix=uid()[:8]
    graph=dict(name="网关"+suffix,version=1,nodes=[
        dict(id="s",type="start",name="输入",x=0,y=0,config={}),
        dict(id="review",type="human",name="人工审核",x=250,y=0,config=dict(message="人工审核 {{text}}")),
        dict(id="z",type="end",name="答复",x=500,y=0,config=dict(template="已审核 "+suffix))],
        edges=[dict(id=a+b,port="next",to=b,**{"from":a}) for a,b in [("s","review"),("review","z")]])
    saved=api("/workflows",dict(graph=graph))
    agent=api("/agents",dict(id=uid(),config=dict(name="网关"+suffix,persona="核对请求",opening="你好")))
    assert api("/agents/"+agent["id"])["workflowId"]==agent["workflowId"]
    assert api("/workflows/"+saved["id"])["id"]==saved["id"]
    rid=api("/runs",dict(workflowId=saved["id"],workflowRevision=saved["revision"],graph=saved["graph"],input=suffix))["runId"]
    for link in ("?workflow="+saved["id"],"agents.html?agent="+agent["id"],"logs.html?runId="+rid):
        static(link)
    path="/runs/"+rid
    deadline=time.monotonic()+7
    while time.monotonic()<deadline:
        snapshot=api(path)
        if snapshot["run"]["status"]=="waiting_approval":
            break
        time.sleep(.05)
    assert snapshot["run"]["status"]=="waiting_approval",snapshot["run"]["status"]
    seqs=[]
    timings=[]
    events=PREFIX+path+"/events"
    def read(r):
        header={}
        while True:
            line=r.readline()
            assert line,"意外丢失 SSE"
            if line==b"\n":
                if not header:continue
                parsed=json.loads(header["data"])
                assert parsed["seq"]==int(header["id"])==len(seqs)+1
                assert parsed["kind"]==header["event"] and parsed["runId"]==rid
                seqs.append(parsed["seq"])
                return parsed
            if line.startswith(b":"):
                assert line==b": heartbeat\n"
                return None
            k,_,v=line.decode().strip().partition(": ")
            header[k]=v
    # 依次断线三次。最后同时给一个无效参数和合法头，必须按头续读。
    for query,headers in [("?after=0",{}),("?after=1",{}),("",{"Last-Event-ID":"2"})]:
        t=time.monotonic()
        with request(events+query,extra=headers) as r:
            assert r.status==200 and r.getheader("Content-Type").startswith("text/event-stream")
            assert r.getheader("X-Accel-Buffering")=="no"
            assert read(r)
            timings.append(round(time.monotonic()-t,3))
    t=time.monotonic()
    with request(events+"?after=999999",extra={"Last-Event-ID":"3"}) as r:
        assert r.status==200
        while read(r)["kind"]!="run.waiting_approval":
            pass
        timings.append(round(time.monotonic()-t,3))
        assert seqs[-1]==snapshot["run"]["lastSeq"]
        assert read(r) is None
        heartbeat=round(time.monotonic()-t,3)
        assert 14<=heartbeat<=19,heartbeat
        t=time.monotonic()
        api(path+"/approvals/"+snapshot["pendingApproval"]["approvalId"]+"/decision",dict(decision="approve"))
        while read(r)["kind"]!="run.succeeded":
            pass
        timings.append(round(time.monotonic()-t,3))
        assert r.read()==b""
    assert max(timings)<5,timings
    with request(events+"?after="+str(seqs[-1])) as r:
        assert r.status==204
    with request(events,extra={"Last-Event-ID":str(seqs[-1])}) as r:
        assert r.status==204
    assert api(path)["run"]["lastSeq"]==seqs[-1]
    assert api(path+"/nodes/z")["output"]["text"]=="已审核 "+suffix
    assert rid in json.dumps(api("/request-logs/"+rid))
    assert rid in json.dumps(api("/request-logs?workflowId="+saved["id"]))
    return dict(layers=2 if two_layers else 1,host=browser,runId=rid,agentId=agent["id"],workflowId=saved["id"],suffix=suffix,seqCount=len(seqs),heartbeat=heartbeat,
                eventSeconds=timings,status=[403,413,404,204],neighbor=two_layers)


def in_network():
    deadline=time.monotonic()+40
    while time.monotonic()<deadline:
        try:
            c=http.client.HTTPConnection("127.0.0.1",8080,timeout=2)
            c.request("GET",PREFIX+"/health")
            if c.getresponse().status==200:break
            c.close()
        except OSError:pass
        time.sleep(.2)
    assert time.monotonic()<deadline,"内层代理未就绪"
    with ThreadPoolExecutor(2) as pool:
        print(json.dumps(list(pool.map(check,(False,True)))),flush=True)


def launch():
    cli=argparse.ArgumentParser()
    cli.add_argument("--nginx",default="nginx:stable-alpine")
    cli.add_argument("--browser",action="store_true",help="为后台浏览器临时绑定一个随机本机回环端口")
    cli.add_argument("--frontend",required=True)
    cli.add_argument("--backend",required=True)
    args=cli.parse_args()
    label="helm-gateway-"+uid()[:10]
    root=Path(__file__).resolve().parents[2]
    docker=lambda *argv:subprocess.check_output(["docker",*argv],text=True).strip()
    network=docker("network","create","--internal",label)
    public=docker("network","create",label+"-web") if args.browser else None
    services=[]
    def start(*options):
        service=docker("run","--rm","-d","--read-only",*options)
        services.append(service)
        return service
    def web(name,image,config=None):
        mount=["--mount","type=bind,src="+str(config)+",dst=/etc/nginx/conf.d/default.conf,readonly"] if config else []
        bind=["--network",label,"--network-alias",name]
        if args.browser and name=="outer":
            bind=["-p","127.0.0.1::8080","--network",label+"-web"]
        return start(*bind,"--tmpfs","/var/cache/nginx","--tmpfs","/var/run",*mount,image)
    try:
        with tempfile.TemporaryDirectory(prefix="helm-test-") as folder:
            proxy=Path(folder)/"outer.conf"
            proxy.write_text(outer())
            web("frontend",args.frontend)
            private=web("inner",args.nginx,root/"deploy/gateway.conf")
            if args.browser:
                # 外层实例独占临时回环端口。内部网络没有对宿主开放的 API 端口。
                addr=docker("inspect","--format","{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",private)
                proxy.write_text(outer().replace("inner:8080",addr+":8080"))
            edge=web("outer",args.nginx,proxy)
            if args.browser:
                docker("network","connect","--alias","outer",label,edge)
            port=docker("port",edge,"8080/tcp").rsplit(":",1)[1] if args.browser else "18080"
            server=start("--network","container:"+private,"--cap-drop=ALL","--cap-add=SETUID","--cap-add=SETGID",
                "--cap-add=SYS_CHROOT","--tmpfs","/tmp:rw,noexec,nodev,nosuid,mode=1777,size=256m",
                "--security-opt","no-new-privileges","-e","MODEL_UI_BIND=127.0.0.1:18080",
                "-e","MODEL_UI_DATA_DIR=/tmp/helm","-e","MODEL_UI_GATEWAY_PORT="+port,
                "-e","MODEL_UI_ALLOWED_ORIGINS=",args.backend)
            result=subprocess.run(["docker","exec","--user","10001:10001","-i",server,"python","-I","-B","-"],
                            input=Path(__file__).read_bytes(),check=True,timeout=100,stdout=subprocess.PIPE)
            print(result.stdout.decode(),flush=True)
            if args.browser:
                print("http://127.0.0.1:"+port+PUBLIC,flush=True)
                input()
    except Exception:
        for service in services:
            subprocess.run(["docker","logs","--tail","4",service],check=False)
        raise
    finally:
        for service in reversed(services):
            subprocess.run(["docker","stop","-t","2",service],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=False)
        docker("network","rm",network)
        if public:docker("network","rm",public)


if __name__=="__main__":
    if sys.argv[0]=="-":in_network()
    else:launch()

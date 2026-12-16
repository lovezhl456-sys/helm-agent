"""012 AC-006。只启动无网络、无宿主数据的独立 Docker 副本，结束后一并回收。"""
import concurrent.futures
import http.client
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
import uuid

uid = lambda: str(uuid.uuid4())


def api(method, path, body=None, expected=200):
    conn = http.client.HTTPConnection("127.0.0.1", 18080, timeout=20)
    try:
        conn.request(method, "/api/model-ui/v1"+path, None if body is None else json.dumps(body),
                     {"Origin":"http://127.0.0.1:18080","Content-Type":"application/json","Idempotency-Key":uid()})
        response = conn.getresponse()
        obj = json.loads(response.read())
        assert response.status==expected, (method,path,response.status,str(obj)[:320])
        return obj
    finally:
        conn.close()


def check(disabled):
    end=time.monotonic()+40
    while time.monotonic()<end:
        try:
            api("GET","/health")
            break
        except OSError:
            time.sleep(.2)
    assert time.monotonic()<end,"Java 健康检查未就绪"
    assert os.getuid()==10001 and "CapEff:\t0000000000000000" in Path("/proc/1/status").read_text()
    assert not Path("/sys/class/net/eth0").exists()
    shape=lambda name,field:dict(type="object",properties={name:field},required=[name])
    draft=dict(name="退款合计",inputSchema=shape("rows",dict(type="array",items=dict(type="integer"))),
               outputSchema=shape("amount",dict(type="integer")),
               code="import pandas as pd\ndef main(inputs): return {'amount':int(pd.Series(inputs['rows']).sum())}")
    def test(code,status=200):
        return api("POST","/functions/test",dict(draft=dict(draft,code=code),input=dict(rows=[20,30])),status)
    def ids():
        return {p.name for p in Path("/proc").iterdir() if p.name.isdigit() and p.stat().st_uid==10002}
    env=api("GET","/functions/runtime",expected=503 if disabled else 200)
    details=api("GET","/functions/runtime?describe=true")
    assert details["available"] is (not disabled) and details["engine"]=="jep"
    kb="/knowledge-bases/"+api("POST","/knowledge-bases",dict(name="售后政策"),201)["id"]
    api("POST",kb+"/faqs",dict(revision=1,question="退款到账时间",answer="三个工作日",tags=["售后"]),201)
    found=api("POST",kb+"/search",dict(query="钱什么时候回来",topK=3,contentTags=["售后"]),503 if disabled else 200)
    if disabled:
        assert env["error"]["code"]==test(draft["code"],503)["error"]["code"]=="FUNCTION_RUNTIME_UNAVAILABLE"
        assert found["error"]["code"]=="SEMANTIC_UNAVAILABLE" and not ids()
        return dict(isolationDisabled=503,encodingDisabled=503)
    assert env["available"] and env["engine"]=="jep" and env["python"]=="3.12.13" and env["jep"]=="4.4.0"
    assert env["packages"]==dict(pandas="2.2.3",numpy="2.2.4")
    hit=found["hits"][0]
    assert hit["keywordScore"]==0 and hit["semanticScore"]>0 and hit["text"]=="三个工作日"
    before=ids()
    assert len(before)==1
    sentinel=Path("/tmp/private-"+uid())
    sentinel.write_text("隔离测试标记")
    code="""import socket, os, pathlib, sys, numpy, pandas
def main(inputs):
    assert sys.version_info[:3] == (3,12,13)
    assert (pandas.__version__,numpy.__version__)==('2.2.3','2.2.4')
    assert os.getuid()==10002 and not os.path.exists('/proc')
    assert not any(k.startswith('MODEL_UI_') for k in os.environ)
    for filename in ['__SENTINEL__','/tmp/helm-data/workflows.sqlite3','/app/model-ui-service.jar','/run/secrets/model.json']:
        try:
            pathlib.Path(filename).read_bytes()
        except OSError:
            pass
        else:
            raise ValueError('读取了非运行时文件')
    for call in [socket.socket, os.fork]:
        try:
            call()
        except PermissionError:
            continue
        raise ValueError('隔离不完整')
    return {'amount':50}
""".replace("__SENTINEL__",str(sentinel))
    assert test(code)["result"]["amount"]==50
    fid=uid()
    fp="/functions/"+fid
    initial=api("POST","/functions",dict(id=fid,draft=draft),201)
    v1=api("POST",fp+"/publish",dict(revision=initial["revision"]))
    v2code=draft["code"].replace(".sum())",".sum())+5")
    second=api("PUT",fp,dict(revision=v1["revision"],draft=dict(draft,code=v2code)))
    v2=api("POST",fp+"/publish",dict(revision=second["revision"]))
    assert v2["latestVersion"]==2
    def run(version):
        config=dict(functionId=fid,functionVersion=str(version),bindings=dict(rows=dict(source="literal",value=[20,30])))
        graph=dict(name="换货核验",version=1,nodes=[
            dict(id="s",type="start",name="开始",x=0,y=0,config={}),
            dict(id="f",type="function",name="核验",x=220,y=0,config=config),
            dict(id="z",type="end",name="结束",x=440,y=0,config=dict(template="{{result.amount}}"))],
            edges=[dict(id="e"+a,port="next",to=b,**{"from":a}) for a,b in [("s","f"),("f","z")]])
        run=api("POST","/runs",dict(graph=graph,input="退款"),202)["runId"]
        t=time.monotonic()
        while time.monotonic()-t<20:
            state=api("GET","/runs/"+run)
            if state["run"]["status"] in {"succeeded","failed","cancelled"}:
                break
            time.sleep(.1)
        assert state["run"]["status"]=="succeeded",state.get("error")
        call=api("GET","/runs/"+run+"/nodes/f")["output"]["functionCall"]
        assert call["version"]==version and call["id"]==fid
        return state["outputs"][0]["text"]
    versions=[run(1),run(2)]
    assert versions==["50","55"]
    busy="import time\ndef main(inputs):\n    time.sleep(18)\n    return {'amount':1}"
    tick=time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        tasks=[pool.submit(test,busy,422) for _ in range(2)]
        while len(ids())<3 and time.monotonic()-tick<4:
            time.sleep(.04)
        assert len(ids())==3
        assert test(draft["code"],429)["error"]["code"]=="FUNCTION_BUSY"
        assert all(task.result()["error"]["code"]=="FUNCTION_TIMEOUT" for task in tasks)
    timeout=round(time.monotonic()-tick,2)
    assert 7.8<=timeout<11 and ids()==before
    overflow="def main(inputs): return {'amount':'A'*100000}"
    assert test(overflow,422)["error"]["code"]=="FUNCTION_OUTPUT_LIMIT"
    memory="import time\ndef main(inputs):\n    x=bytearray(530*1024*1024)\n    time.sleep(2)\n    return {'amount':1}"
    assert test(memory,422)["error"]["code"]=="FUNCTION_MEMORY"
    assert ids()==before and test(draft["code"])["result"]["amount"]==50
    return dict(arch=platform.machine(),packages=env["packages"],python=env["python"],jep=env["jep"],
                pinnedReturns=versions,semantic=hit["semanticScore"],slots=2,busy=429,timeout=timeout,
                terminated=True,privateFiles=False,network=False,spawn=False,memoryMiB=512,outputKiB=96)


def launch(image, disabled):
    args=["docker","run","-d","--rm","--read-only","--network=none","--pids-limit=192",
          "--tmpfs","/tmp:rw,noexec,nodev,nosuid,size=256m,mode=1777","--security-opt=no-new-privileges",
          "--cap-drop=ALL","--cap-add=SETGID","--cap-add=SETUID","-e","MODEL_UI_BIND=127.0.0.1:18080",
          "-e","MODEL_UI_DATA_DIR=/tmp/helm-data"]
    args+=["-e","MODEL_UI_KNOWLEDGE_RUNTIME=/missing"] if disabled else ["--cap-add=SYS_CHROOT"]
    container=subprocess.check_output(args+[image],text=True).strip()
    try:
        subprocess.run(["docker","exec","-i","--user","10001:10001",container,"python","-I","-B","-","off" if disabled else "on"],
                       input=Path(__file__).read_bytes(),check=True,timeout=150)
    except Exception:
        subprocess.run(["docker","logs","--tail=12",container],check=False)
        raise
    finally:
        subprocess.run(["docker","stop","-t","3",container],check=False,stdout=subprocess.DEVNULL)


if __name__=="__main__":
    if sys.argv[0]=="-":
        print(json.dumps(check(sys.argv[1]=="off"),ensure_ascii=False),flush=True)
    else:
        if len(sys.argv)!=2:
            raise SystemExit("用法：python3 runtime-acceptance.py <镜像>")
        for disabled in (False,True):
            launch(sys.argv[1],disabled)

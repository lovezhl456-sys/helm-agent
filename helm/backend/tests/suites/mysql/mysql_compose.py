"""012 发布镜像桌面入口、只读阶段、SQLite 交接和命名卷持久化。仅使用本进程的 Compose 项目。"""
import http.client
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time

from tests.support.mysql.history import prepare, check, long_request
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.runtime_support import ROOT, await_value, free_port, request_of

HELM=ROOT.parent


def run():
    port=free_port()
    project="helm_check_"+secrets.token_hex(6)
    base=f"http://127.0.0.1:{port}"
    root="/api/model-ui/v1"
    with tempfile.TemporaryDirectory(prefix="helm-standalone-") as tmp:
        directory=Path(tmp)/"deployment"
        env={**os.environ,"COMPOSE_PROJECT_NAME":project,"HELM_PRIVATE_DIR":str(directory),"HELM_PORT":str(port),
             "HELM_DB_ROLE":"serving","HELM_ALLOWED_ORIGINS":"","HELM_TEAM_FILE":"","HELM_MCP_TRIALS":""}
        def execute(args, *, fail=None, role="serving"):
            r=subprocess.run(args,cwd=HELM,env={**env,"HELM_DB_ROLE":role},text=True,timeout=240,capture_output=True)
            if fail:
                assert r.returncode and fail in r.stderr+r.stdout,(args[:4],r.stderr[-320:])
            else:
                assert r.returncode==0,(args[:4],r.returncode,r.stderr[-740:],r.stdout[-320:])
            return r.stdout

        def compose(*args,**kwargs):
            return execute(["docker","compose","-p",project,*args],**kwargs)

        def job(action,**kwargs):
            return compose("run","--rm","-e","MODEL_UI_DB_JOB="+action,"migrate",**kwargs)

        def http_call(method,path,body=None,headers=None):
            conn=http.client.HTTPConnection("127.0.0.1",port,timeout=10)
            try:
                conn.request(method,path,json.dumps(body).encode() if body is not None else None,
                             {"Origin":base,"Content-Type":"application/json","Idempotency-Key":uid(),**(headers or {})})
                result=conn.getresponse()
                return result.status,result.read()
            finally:
                conn.close()

        def api(method,path,body=None,key=None):
            status,response=http_call(method,root+path,body,{"Idempotency-Key":key or uid()})
            return status,json.loads(response) if response.startswith(b"{") else {}

        def health():
            try:return api("GET","/health")[1]
            except OSError:return {}

        def ready(write):
            h=await_value(health,lambda row:row.get("readReady") and row.get("writeReady")==write,timeout=60)
            assert not h["modelConfigured"] and h["database"]=="mysql"
            assert set(compose("ps","--services","--status","running").splitlines())=={"frontend","backend","nginx","mysql"}
            assert compose("port","nginx","8080").strip()=="127.0.0.1:"+str(port)
            for service in ("backend","frontend","mysql"):
                target=compose("ps","-q",service).strip()
                assert execute(["docker","inspect","--format","{{json .HostConfig.PortBindings}}",target]).strip() in ("{}","null")
            for uri in ("/practice/model-ui/","/practice/model-ui/workflows.html","/practice/model-ui/agents.html","/practice/model-ui/shared/workspace/styles.css","/practice/model-ui/features/team/team.js"):
                status,content=http_call("GET",uri)
                assert status==200 and len(content)>50,(uri,status)
            # 旧嵌入地址和新路径应直接返回相同脚本，不能误命中 HTML 兜底页。
            code, component = http_call("GET", "/practice/model-ui/shared/model/model-ui.js")
            assert code == 200 and b"customElements.define" in component
            assert http_call("GET", "/practice/model-ui/model-ui.js?v=previous") == (code, component)
            for secret in ("/private/mysql.json","/practice/model-ui/model.json","/practice/model-ui/workflows.sqlite3"):
                assert http_call("GET",secret)[0]==404

        old=Lab(seed=False)
        source=old.rt.dir
        def handoff(action,**kwargs):
            return execute([sys.executable,"-B","deploy/handoff.py",action,"--legacy-dir",str(source)],**kwargs)
        try:
            evidence=prepare(source/"workflows.sqlite3")
            old.rt.start()
            execute([sys.executable,"-B","deploy/prepare.py"])
            compose("up","-d","mysql")
            job("init")
            job("check",fail="MYSQL_FROZEN")
            begin=time.monotonic()
            handoff("drain-source")
            assert old.rt.submit(request_of())[0]==503
            handoff("freeze-source",fail="旧进程")
            old.rt.end()
            handoff("freeze-source")
            for mode in ("import","reconcile","rollback-check"):
                job(mode)
            print("完成封存与恢复前核验，耗时",round(time.monotonic()-begin,2),"秒",flush=True)
            compose("up","--no-build","-d",role="verify")
            ready(False)
            check(api,evidence)
            assert api("POST","/runs",request_of())[0]==503
            compose("stop","backend")
            job("activate")
            compose("up","--no-build","-d")
            ready(True)
            check(api,evidence)
            key=uid()
            status,row=api("POST","/runs",long_request(),key)
            assert status==202,(status,row)
            path="/runs/"+row["runId"]
            done=await_value(lambda:api("GET",path)[1],lambda x:x.get("run",{}).get("status")=="succeeded",timeout=30)
            assert len(done["takenEdges"])==2
            assert api("POST","/runs",long_request(),key)[1]["runId"]==row["runId"]
            create,obj=api("POST","/knowledge-bases",{"name":"重建后可检索"})
            assert create==201
            previous=obj["id"]
            if os.getenv("HELM_TEST_BROWSER")=="1":
                print(json.dumps(dict(port=port,project=project,run=row["runId"],agent=evidence["agent"])),flush=True)
                input()
            compose("down")
            compose("up","--no-build","-d")
            ready(True)
            check(api,evidence)
            assert api("GET","/knowledge-bases/"+previous)[1]["name"]=="重建后可检索"
            assert api("POST","/runs",long_request(),key)[1]["runId"]==row["runId"]
            compose("stop","backend")
            job("freeze")
            handoff("restore-source",fail="MYSQL_ALREADY_WRITTEN")
            assert (source/".helm-maintenance").exists()
            print("Compose 四服务、唯一端口、只读和接管、重建、凭据回读、幂等与首写后拒退均通过。")
        finally:
            try:old.__exit__(None,None,None)
            finally:compose("down","--volumes")


if __name__=="__main__":
    run()

"""已验收镜像切换与失权自动重启。只使用全新临时 Compose 项目，不接受真实项目名和数据库地址。"""
import argparse
import fcntl
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time
from tests.support.runtime_support import ROOT, await_value, free_port, human_graph, request_of

ROOT_APP=ROOT.parent


def previous_images(previous, current):
    """旧清单由操作者另行保留。公开仓库和 CI 均不携带历史发布记录。"""
    if not previous.is_file() or previous.is_symlink():
        raise ValueError("请提供可读取的旧版清单文件")
    old=json.loads(previous.read_text())
    if (not re.fullmatch(r"[a-f0-9]{40,64}",old.get("sourceCommit",""))
            or old["sourceCommit"]==current["sourceCommit"]):
        raise ValueError("请使用不同版本的已核验发布清单")
    names={}
    for role in ("backend","frontend","nginx","mysql"):
        image=old["images"][role]
        if not re.fullmatch(r"sha256:[a-f0-9]{64}",image["id"]):
            raise ValueError("前一版本镜像缺少有效摘要")
        tag=old["tags"].get(role)
        if role in ("nginx","mysql"):
            if image["id"]!=current["images"][role]["id"]:
                raise ValueError("该检查仅支持网关和数据库镜像不变的应用升级")
            if not tag and image.get("references"):
                tag=image["references"][0]
        # 标签会写入临时环境文件，仅允许仓库名、标签和不可变镜像摘要。
        if not tag or not re.fullmatch(r"[a-z0-9][a-z0-9._/-]*(?::[0-9]+/[a-z0-9._/-]+)?(?::[A-Za-z0-9_.-]+|@sha256:[a-f0-9]{64})",tag):
            raise ValueError("历史清单缺少合法镜像标签或摘要 "+role)
        names["HELM_"+role.upper()+"_IMAGE"]=tag
    return old,names


def run(previous):
    if not __debug__:
        raise RuntimeError("升级验收必须开启断言")
    current=json.loads((ROOT_APP/"deploy/release.json").read_text())
    old,names=previous_images(previous,current)
    revision=current["sourceCommit"]
    project="helm_upgrade_"+secrets.token_hex(8)
    port=free_port()
    assert port not in {8080,18080}
    with tempfile.TemporaryDirectory(prefix="helm-switch-") as tmp:
        path=Path(tmp)/"qa"
        env={k:v for k,v in os.environ.items() if not k.startswith(("HELM_","MODEL_UI_","COMPOSE_"))}
        env.update(COMPOSE_PROJECT_NAME=project,HELM_PRIVATE_DIR=str(path),HELM_PORT=str(port),
                   COMPOSE_FILE=str(ROOT_APP/"compose.yaml"),HELM_DB_ROLE="serving")
        env.update(names)

        def execute(*cmd,fail=None,body=None):
            result=subprocess.run(cmd,input=body,cwd=ROOT_APP,env=env,text=True,capture_output=True,timeout=280)
            if fail:
                assert result.returncode and fail in result.stdout+result.stderr,(cmd[:3],result.returncode,result.stderr[-350:])
            else:
                assert result.returncode==0,(cmd[:3],result.returncode,result.stdout[-350:],result.stderr[-380:])
            return result.stdout.strip()

        def compose(*cmd,**kw):
            assert env["COMPOSE_PROJECT_NAME"]==project and project.startswith("helm_upgrade_")
            return execute("docker","compose","-p",project,*cmd,**kw)

        def api(method,url,data=None):
            link=http.client.HTTPConnection("127.0.0.1",port,timeout=30)
            try:
                link.request(method,"/api/model-ui/v1"+url,json.dumps(data).encode() if data is not None else None,
                             {"Content-Type":"application/json","Origin":"http://127.0.0.1:"+str(port),"Idempotency-Key":uid()})
                resp=link.getresponse()
                raw=resp.read()
                assert 200<=resp.status<300,(url,resp.status,raw[:150])
                return json.loads(raw)
            finally:
                link.close()

        def ready():
            execute(sys.executable,"-B","deploy/wait-ready.py","--port",str(port))
            await_value(lambda:execute("docker","inspect","--format","{{.State.Health.Status}}",compose("ps","-q","backend")),
                        lambda v:v=="healthy",timeout=30)

        def database():
            return compose("ps","-q","mysql")

        def uid():
            import uuid
            return str(uuid.uuid4())

        def act(*cmd,**kw):
            return execute(sys.executable,"-B","deploy/switch.py",*cmd,**kw)

        def submit(body,status):
            rid=api("POST","/runs",body)["runId"]
            return await_value(lambda:api("GET","/runs/"+rid),lambda v:v["run"]["status"]==status,timeout=30),rid

        for role,name in names.items():
            expected=old["images"][role[5:-6].lower()]["id"]
            assert execute("docker","image","inspect","--format","{{.Id}}",name)==expected
        execute(sys.executable,"-B","deploy/prepare.py")
        (path/"env").write_text("".join("export "+k+"="+v+"\n" for k,v in names.items()))
        (path/"release.json").write_text(json.dumps(old))
        try:
            compose("up","-d","mysql")
            for op in ("init","activate"):
                compose("run","--rm","-e","MODEL_UI_DB_JOB="+op,"migrate")
            compose("up","--no-build","-d")
            ready()
            original=database()
            backend=compose("ps","-q","backend")
            f=os.open(path,os.O_RDONLY)
            try:
                fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
                act("--apply",revision,fail="另一个发布任务")
            finally:
                os.close(f)
            _,pending=submit(human_graph(),"waiting_approval")
            act("--apply",revision,fail="在途任务")
            assert compose("ps","-q","backend")==backend
            api("POST","/runs/"+pending+"/cancel",{})
            evidence,rid=submit(request_of(),"succeeded")
            act("--apply","0"*40,fail="批准的提交")
            assert compose("ps","-q","backend")==backend
            print("隔离预检已阻止并行发布、挂起中的切换和错误提交",flush=True)
            print(act("--apply",revision),flush=True)
            for role,tag in current["tags"].items():
                key="HELM_"+role.upper()+"_IMAGE"
                env[key]=tag
                assert "export "+key+"="+tag in (path/"env").read_text().splitlines()
            assert json.loads((path/"release.json").read_text())==current
            assert database()==original
            assert "保持运行" in act("--apply",revision)
            assert api("GET","/runs/"+rid)["run"]==evidence["run"]
            head=api("POST","/knowledge-bases",{"name":"验收手册"})
            kb="/knowledge-bases/"+head["id"]
            api("POST",kb+"/faqs",dict(revision=head["revision"],question="退款申请编号",answer="请在详情页查看",tags=["售后"]))
            for _ in range(2):
                result=api("POST",kb+"/search",dict(query="退款申请编号",contentTags=["售后"],topK=1))
                assert result["hits"][0]["text"]=="请在详情页查看"
            assert not api("POST",kb+"/search",dict(query="退款申请编号",contentTags=["其他"],topK=1))["hits"]
            snap=api("GET","/operations")
            assert snap["retrieval"]["persistent"] and snap["retrieval"]["queryHits"]>0
            assert snap["database"]["onLoss"]=="restart"
            assert snap["capacity"]["total"]==0 and snap["dependencies"]["functionReady"]
            # 只更改刚刚创建的独立临时库。记录容器自动重启与应用换代，禁止手工拉起顶替实测。
            backend=compose("ps","-q","backend")
            def restarts():
                return int(execute("docker","inspect","--format","{{.RestartCount}}",backend))
            assert backend and database()==original and restarts()==0
            start=time.monotonic()
            compose("exec","-T","mysql","sh","-c",'MYSQL_PWD="$(cat /run/secrets/schema)" mysql -h127.0.0.1 -uhelm_schema -NB helm',
                    body="UPDATE helm_write_authority SET lease_until_ms=0 WHERE singleton_id=1 AND write_mode='serving';")
            await_value(restarts,lambda n:n>=1,timeout=55)
            ready()
            delay=round((time.monotonic()-start)*1000)
            restored=api("GET","/operations")
            assert restored["database"]["epoch"]==snap["database"]["epoch"]+1
            assert restored["database"]["writer"]=="serving" and restarts()==1
            assert database()==original and api("GET","/runs/"+rid)["run"]==evidence["run"]
            assert api("POST",kb+"/search",dict(query="退款申请编号",contentTags=["售后"],topK=1))==result
            submit(request_of(),"succeeded")
            print(json.dumps(dict(mysqlUnchanged=True,queueGuard=True,admissionAfterRestart=True,
                                  automaticRestarts=restarts(),healthyMs=delay,history=True,semantic=True,
                                  release=revision)),flush=True)
        finally:
            compose("down","--volumes")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous-manifest",type=Path,required=True,help="可信的前一版本发布清单，独立存放于仓库之外")
    run(parser.parse_args().previous_manifest)

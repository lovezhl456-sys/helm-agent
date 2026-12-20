"""010 模板预检与安全子图。验证缺失、授权撤销、预检后真实失败和调用次数。"""
from copy import deepcopy
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
import subprocess
from tests.support.authoring_fixture import AuthoringFixture
from tests.support.identity import uid
from tests.support.runtime_support import Runtime, ROOT, model_graph, request_of
from tests.support.team import Member, enable


def fixture_graphs():
    script="""global.window=global;require('./shared/workflow/catalog.js');
        process.stdout.write(JSON.stringify(Object.fromEntries(FlowKit.scenes.filter(s=>s.group)
          .map(s=>[s.id,FlowKit.example(s.id,undefined,true)]))));"""
    return json.loads(subprocess.check_output(["node","-e",script],cwd=ROOT.parent/"frontend"))


def run():
    graphs=fixture_graphs()
    assert len(graphs)==9
    mock=AuthoringFixture()
    rt=Runtime(ROOT/"deploy/java-test-service.sh",mock)
    if os.getenv("MODEL_UI_QUALITY_JAR"):
        import shutil
        shutil.copy2(os.environ["MODEL_UI_QUALITY_JAR"],rt.dir/"acceptance-service.jar")
    def persisted():
        with closing(sqlite3.connect(rt.dir/"workflows.sqlite3")) as db:
            return [db.execute("SELECT count(*) FROM "+name).fetchone()[0] for name in ("runs","run_nodes","model_calls")]
    try:
        rt.start()
        user=Member(rt)
        def check(graph,**fields):
            return user.call("POST","/template-check",dict(graph=graph,**fields))
        def run_graph(graph,report,status=None,consent=True,**fields):
            return user.call("POST","/template-check/run",dict(graph=graph,input="请核对订单 A1024",**fields),status,
                             {"X-Preflight":report["token"],"X-External-Consent":"yes" if consent else "no"})
        for name,graph in graphs.items():
            result=check(graph)
            assert result["ready"]==(name!="doc-title"), (name,result)
        assert not mock.rounds and not mock.calls and persisted()==[0,0,0]
        doc=graphs["doc-title"]
        head=user.call("POST","/workflows",dict(graph=doc),201)
        assert user.call("GET","/workflows/"+head["id"])["graph"]["nodes"][1]["config"]["requiredTool"]=="microsoft_docs_fetch"
        assert run_graph(doc,check(doc),422)["error"]["code"]=="DEPENDENCY_MISSING"
        source=graphs["support"]
        graph=deepcopy(source)
        head=user.call("POST","/workflows",dict(graph=graph),201)
        binding=dict(workflowId=head["id"],workflowRevision=head["revision"])
        initial=check(graph,**binding)
        assert run_graph(graph,initial,409,False,**binding)["error"]["code"]=="EXTERNAL_CONFIRMATION"
        config=json.loads((rt.dir/"model.json").read_text())
        empty=deepcopy(config)
        for p in empty["providers"].values():p["api_key"]=""
        rt.write_config(empty)
        blocked=check(graph,**binding)
        assert not blocked["ready"] and [n["id"] for n in blocked["nodes"] if n.get("blocked")]==["model"]
        assert run_graph(graph,initial,422,**binding)["error"]["code"]=="DEPENDENCY_MISSING"
        raw=user.call("POST","/runs",dict(graph=graph,input="缺模型测试",**binding),422)
        assert raw["error"]["code"]=="DEPENDENCY_MISSING"
        selected=[n["id"] for n in blocked["nodes"] if not n.get("skip")]
        payload=dict(graph=graph,input="请核对订单 A1024",selected=selected)
        partial=user.call("POST","/template-check/partial",payload)
        assert partial["status"]=="partial" and partial["executed"]>=2
        assert {x["id"] for x in partial["steps"] if x.get("skip")}>={"model","end"}
        user.call("POST","/template-check/partial",dict(payload,selected=selected+["model"]),400)
        assert not mock.rounds and persisted()==[0,0,0]
        # 两路并行，允许独立的结束节点产出，但不能用安全分支替代整图结论。
        branch=model_graph("deepseek","deepseek-flash")["graph"]
        branch["nodes"].append(dict(id="independent",type="end",x=300,y=160,name="独立安全输出",config={"template":"安全 {{question}}"}))
        branch["edges"].append({"id":"safe","from":branch["nodes"][0]["id"],"to":"independent","port":"next"})
        safe=check(branch)
        part=user.call("POST","/template-check/partial",dict(graph=branch,input="请求",selected=[n["id"] for n in safe["nodes"] if not n.get("skip")]))
        assert [n.get("text") for n in part["steps"] if n["id"]=="independent"]==["安全 请求"]
        rt.write_config(config)
        assert check(graph,**binding)["ready"]
        changed=deepcopy(config)
        for provider in changed["providers"].values():provider["base_url"]=mock.url+"/different"
        rt.write_config(changed)
        assert run_graph(graph,initial,409,**binding)["error"]["code"]=="PREFLIGHT_CHANGED"
        assert not mock.rounds and persisted()==[0,0,0]
        rt.write_config(config)
        marker=run_graph(graph,check(graph,**binding),202,**binding)["runId"]
        assert rt.wait(marker)["run"]["status"]=="succeeded"
        # 实际受理后出现网络失败，必须保留真实运行记录。
        bad=deepcopy(config)
        for p in bad["providers"].values():p["base_url"]="http://127.0.0.1:1/invalid"
        rt.write_config(bad)
        failure=run_graph(graph,check(graph,**binding),202,**binding)["runId"]
        assert rt.wait(failure)["run"]["status"]=="failed" and persisted()[0]==2
        rt.write_config(config)
        admin=Member(rt,enable(rt))
        grant=dict(name="模板试运行",actions=["view","debug"],resources={"workflows":[head["id"]],"models":["*"]},active=True)
        issued=admin.call("POST","/team/members",grant,201)
        user=Member(rt,issued["accessKey"])
        permitted=check(graph,**binding)
        assert permitted["ready"]
        grant["resources"]["models"]=[]
        admin.call("PUT","/team/members/"+issued["id"],dict(grant,revision=issued["revision"]))
        run_graph(graph,permitted,401,**binding)
        user=Member(rt,issued["accessKey"])
        assert not check(graph,**binding)["ready"]
        rejected=run_graph(graph,permitted,422,**binding)
        assert rejected["error"]["code"]=="DEPENDENCY_MISSING" and persisted()[0]==2
        print("九场景预检、模板草稿、同事务复核、撤权与变更零派发、独立安全分支、外调同意和真实失败留痕通过。")
    finally:
        rt.close()
        mock.close()


if __name__=="__main__":run()

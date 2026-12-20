"""010 AC031–035 真实回环 HTTP、MCP、工作流与 JEP，模型为隔离协议替身。"""
import json
import os
import shutil
from tests.support.authoring_fixture import AuthoringFixture
from tests.support.functions import DRAFT, ROWS
from tests.support.quality.refund import provision
from tests.support.quality.knowledge import asset
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.runtime_support import ROOT, Runtime, model_graph, request_of
from tests.support.team import Member, enable


def mcp_cases():
    mock=AuthoringFixture()
    rt=Runtime(ROOT/"deploy/java-test-service.sh",mock)
    if os.getenv("MODEL_UI_QUALITY_JAR"):shutil.copy2(os.environ["MODEL_UI_QUALITY_JAR"],rt.dir/"acceptance-service.jar")
    try:
        rt.start()
        api=Member(rt).call
        spec={"name":"试调回环","endpoint":mock.url+"/mcp","token":"test-mcp-credential","tools":[]}
        spec["tools"]=api("POST","/mcp/discover",spec)["tools"]
        saved=api("POST","/mcp/servers",spec)
        key=saved["id"]
        endpoint="/resource-impact/mcp/"+key
        def tools():return api("GET",endpoint)["tools"]
        assert all(not t["trialMode"] and t["trial"]["state"]=="unverified" for t in tools())
        test=dict(tool="echo",revision=saved["revision"],arguments={"text":"不得回显的原文"},consent=True)
        api("POST",endpoint+"/trial",test,403)
        assert not mock.calls
        rt.end()
        rt.extra_env["MODEL_UI_MCP_TRIALS"]=json.dumps({key:{"revision":saved["revision"],"tools":{"echo":"isolated"}}})
        rt.start()
        assert tools()[0]["trialMode"]=="isolated"
        api("POST",endpoint+"/trial",dict(test,tool="upper"),403)
        api("POST",endpoint+"/trial",dict(test,consent=False),403)
        req=model_graph("deepseek","deepseek-flash")
        assert rt.wait(rt.create(req))["run"]["status"]=="succeeded"
        assert tools()[0]["workflow"]["state"]=="unverified" and not mock.calls
        result=api("POST",endpoint+"/trial",test)
        assert result["success"] and len(mock.calls)==1 and result["blocks"][0]["digest"]
        assert "不得回显" not in json.dumps(result,ensure_ascii=False)
        assert tools()[0]["trial"]["state"]=="verified" and tools()[0]["workflow"]["state"]=="unverified"
        req["graph"]["nodes"][1]["config"]["mcpTools"]=[key+"/echo"]
        report=api("POST","/template-check",{"graph":req["graph"]})
        assert report["ready"] and report["external"] and report["write"]
        assert rt.wait(rt.create(req))["run"]["status"]=="succeeded"
        assert tools()[0]["workflow"]["state"]=="verified" and tools()[1]["workflow"]["state"]=="unverified"
        assert len(mock.calls)==2
        model=api("GET","/resource-impact/models/deepseek/deepseek-flash")
        note=model["evidence"]["latest"]["result"]
        assert "实际提交" in note and "供应方回执" in note and "推理强度未证实" in note,note
        saved["tools"][0]["description"]="已修改的工具定义"
        edited=api("PUT","/mcp/servers/"+key,saved)
        assert tools()[0]["trial"]["state"]=="outdated" and tools()[0]["workflow"]["state"]=="outdated"
        assert not tools()[0]["trialMode"]
        api("POST",endpoint+"/trial",dict(test,revision=edited["revision"]),403)
        assert len(mock.calls)==2
        print("发现不等于试调或命中、未获授权零调用、单工具脱敏试调、实际调用、换版待复验及模型回执分列通过。")
    finally:
        rt.close();mock.close()


def workflow_cases():
    with Lab(seed=False) as lab:
        api,_,flow=provision(lab)
        get=lambda path:asset(lab,"GET",path)
        def impact(kind,key):return get("/resource-impact/"+kind+"/"+key)
        lib=get("/agents/"+lab.agent)["config"]["libraries"][0]
        for kind,key in [("knowledge",lib),("apis",api)]:
            report=impact(kind,key)
            assert report["available"] and report["evidence"]["state"]=="unverified"
            refs=report["references"]
            assert not refs["restricted"] and not refs["incomplete"]
            assert {r["lane"] for r in refs["items"]}=={"draft","stable"},refs
            if kind=="apis":
                entries=refs["items"]
                assert any(r["workflowId"]==flow and not r["indirect"] for r in entries),entries
                assert any(r["origin"] and r["origin"]["workflowId"]==flow and r["agentId"]==lab.agent for r in entries)
        reply=asset(lab,"POST","/http-apis/"+api+"/debug",{"revision":1,"values":{"order":"ORDER-17"}})
        assert reply["ok"] and impact("apis",api)["evidence"]["state"]=="verified"
        assert len(lab.model.reads)==1
        f=uid();fpath="/functions/"+f
        created=asset(lab,"POST","/functions",dict(id=f,draft=DRAFT))
        tested=asset(lab,"POST","/functions/test",dict(functionId=f,draft=DRAFT,input={"rows":ROWS}))
        assert tested["result"]["amount"]==50 and impact("functions",f)["evidence"]["state"]=="verified"
        pub=asset(lab,"POST",fpath+"/publish",dict(revision=created["revision"]))
        assert pub["latestVersion"]==1
        req=request_of()
        req["graph"]["nodes"][1].update(type="function",config=dict(functionId=f,functionVersion="1",bindings={"rows":dict(source="literal",value=ROWS)}))
        req["graph"]["nodes"][-1]["config"]={"template":"{{result.amount}}"}
        assert lab.rt.wait(lab.rt.create(req))["outputs"][0]["text"]=="50"
        assert impact("functions",f)["published"]["state"]=="verified"
        asset(lab,"PUT",fpath,dict(revision=pub["revision"],draft=dict(DRAFT,name="修改过的名称")))
        assert impact("functions",f)["evidence"]["state"]=="outdated"
        owner=Member(lab.rt,enable(lab.rt))
        grant=owner.call("POST","/team/members",dict(name="只能看接口",active=True,actions=["view"],resources={"apis":[api]}),201)
        viewer=Member(lab.rt,grant["accessKey"])
        restricted=viewer.call("GET","/resource-impact/apis/"+api)
        assert restricted["references"]["restricted"] and restricted["references"]["visibleTotal"]==0
        assert lab.agent not in json.dumps(restricted) and flow not in json.dumps(restricted)
        viewer.call("GET","/resource-impact/knowledge/"+lib,status=403)
        print("直接与嵌套引用、稳定版、受限范围不泄露、真实接口与 Python 函数验证绑定修订通过。")


if __name__=="__main__":
    mcp_cases()
    workflow_cases()

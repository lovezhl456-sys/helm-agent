"""从工作流恢复、Agent 会话与签名发布入口验证最终答复，明确区分真实受理和隔离回放。"""
import json
from contextlib import closing

from tests.support.authoring_fixture import AuthoringFixture
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.knowledge import asset
from tests.support.quality.repairs import create, until
from tests.support.quality.standards import policy, publish
from tests.support.runtime_support import await_value, model_graph
from tests.support.models.tool_stream import DEEPSEEK, QWEN, VALUES, tool_lab
from tests.support.models.requirements import BACKUP, PRIMARY, RECEIPT, replay
from tests.support.models.store import documents
from tests.support.models.ticket import FORGED, say

LOCK = dict(RECEIPT, lockReply=True)


def locked_flow(tool, message, locked=True, operation=False):
    request = model_graph("deepseek", "deepseek-flash")
    request["input"] = message
    graph = request["graph"]
    check = graph["nodes"][1]["config"]
    path = "nodes.order.text"
    rule = dict(LOCK if locked else RECEIPT, match={"/text":path},
                authorization=dict(source=path, rules=[dict(value=message, tools=[tool])]))
    if operation:
        rule["operation"] = dict(keyPath="/text")
    check.update(mcpTools=[tool], instruction="回执校验步骤", toolCallMode="strict", backupModelId=BACKUP,
                 backupTriggers=["missingCall"], toolPolicy=rule)
    graph["nodes"].append(dict(id="order",type="prompt",name="订单号",x=140,y=0,config=dict(template="{{question}}")))
    graph["edges"][0]["to"] = "order"
    graph["edges"].append({"id":"e3","from":"order","to":"p","port":"next"})
    graph["nodes"][2]["config"]["template"] = "不能用结束模板承诺到账"
    return request


def interactive(rt, model, mcp):
    def api(method, path, body=None):
        status, result = rt.api(method,path,body,uid())
        assert 200<=status<300, (path,status,result.get("error"))
        return result

    service = api("POST","/mcp/servers",dict(name="会话回执",endpoint=mcp.url+"/mcp",
                  token="test-mcp-credential",tools=[mcp.echo]))
    key = service["id"]+"/echo"
    expected = "工具已收到 "+VALUES[0]
    request = locked_flow(key,VALUES[0])
    cfg = request["graph"]["nodes"][1]["config"]
    cfg.update(modelId="/".join(QWEN),backupModelId="/".join(DEEPSEEK))
    request["graph"]["edges"][1]["breakpoint"] = dict(mode="always")
    model.mark,model.case = 0,("normal","normal")
    rid=rt.create(request)
    await_value(lambda:rt.snap(rid),lambda s:s.get("pendingBreakpoint"))
    rt.end(crash=True)
    rt.start()
    api("POST",f"/runs/{rid}/breakpoints/e2/release",{})
    completed=rt.wait(rid)
    assert completed["outputs"][0]["text"]==expected and len(mcp.calls)==1
    assert len(model.requests)==2, "恢复后不再次派发工具或生成答复"
    del request["graph"]["edges"][1]["breakpoint"]

    def create_agent(locked):
        if not locked:
            cfg["toolPolicy"].pop("lockReply")
        saved=api("POST","/workflows",{"graph":request["graph"]})
        flow=dict(workflowId=saved["id"],intent="lookup",description="查订单",priority=1)
        config=dict(name="订单回执",persona="应以业务回执为准",flows=[flow],tools=[key])
        agent=api("POST","/agents",dict(id=uid(),config=config))
        wf=api("GET","/workflows/"+agent["workflowId"])
        child=next(n for n in wf["graph"]["nodes"] if n["config"].get("origin",{}).get("nodeId")=="p")
        source=next(n for n in wf["graph"]["nodes"] if n["config"].get("origin",{}).get("nodeId")=="order")
        bound=child["config"]["toolPolicy"]
        assert bound["match"]["/text"]==bound["authorization"]["source"]=="nodes."+source["id"]+".text"
        return agent, child["id"]

    def session(agent):
        base="/agents/"+agent["id"]+"/sessions"
        return base+"/"+api("POST",base,dict(id=uid()))["id"]

    def turn(path, script, expected_calls, answer=None, error=None):
        model.mark,model.case=len(model.requests),script
        mark=len(mcp.calls)
        request=dict(id=uid(),message=VALUES[0])
        rid=api("POST",path+"/turns",request)["runId"]
        snap=rt.wait(rid)
        assert api("POST",path+"/turns",request)["runId"]==rid
        saved=api("GET",path)["turns"][-1]
        trace=(snap["run"]["status"],snap.get("error"),len(model.requests)-model.mark,len(mcp.calls)-mark)
        assert len(model.requests)-model.mark==len(script) and len(mcp.calls)-mark==expected_calls,trace
        if error:
            assert trace[0]=="failed" and trace[1] and trace[1]["code"]==error and not saved["outputs"],trace
        else:
            assert trace[0]=="succeeded" and saved["outputs"][0]["text"]==snap["outputs"][0]["text"]==answer,trace
        return rid,saved

    intent=say('{"intent":"lookup"}')
    agent,node=create_agent(True)
    path=session(agent)
    rid,history=turn(path,(intent,say(FORGED),"normal","normal"),1,expected)
    assert not rt.node(rid,"answer")["modelCall"]
    assert rt.node(rid,node)["lockReply"]
    assert FORGED not in json.dumps([history,model.requests],ensure_ascii=False)
    # 同一会话下一轮未走锁定分支，必须正常调用自己的答复模型。
    turn(path,(say('{"intent":"other"}'),say("需要其他帮助吗")),0,"需要其他帮助吗")
    turn(path,(intent,"normal",say(FORGED)),1,error="MCP_RECEIPT_MISMATCH")
    # 必须执行另一笔工具与锁定答复有冲突。不能以锁定回执为由悄悄跳过强制步骤。
    wf=api("GET","/workflows/"+agent["workflowId"])
    answer=next(n for n in wf["graph"]["nodes"] if n["id"]=="answer")
    answer["config"]["toolPolicy"]=dict(mode="required")
    api("PUT","/workflows/"+agent["workflowId"],dict(revision=wf["revision"],graph=wf["graph"]))
    turn(session(agent),(intent,"normal","normal"),1,error="MCP_REPLY_CONFLICT")
    legacy,_=create_agent(False)
    turn(session(legacy),(intent,"normal","normal",say("保留原有转述")),1,"保留原有转述")
    print("断点重启和 5 轮 Agent 对照通过，锁定回执穿过子图、答复模型和结束模板。模型",
          len(model.requests),"工具实收",len(mcp.calls))


def published(lab, tool):
    service=asset(lab,"POST","/mcp/servers",dict(name="发布回执",endpoint=tool.url+"/mcp",
                  token="test-mcp-credential",tools=[tool.echo]))
    ref=service["id"]+"/echo"
    key="测试回执"
    expected="工具已收到 "+key
    req=locked_flow(ref,key,operation=True)
    source=asset(lab,"POST","/workflows",dict(graph=req["graph"]))
    lab.agent=lab.new_agent(dict(flows=[dict(workflowId=source["id"],intent="lookup",description="查单",priority=1)]))
    lab.release=lab.register(lab.agent)
    publish(lab)
    # 即使回放目标误标为只读，有业务键的写入也必须留在隔离环境中。
    policy(lab,repairMode="auto",replayTargets=[dict(resourceId=ref,revision=1,access="read")],
           gates=[dict(itemId="refund",mode="observe")])
    lab.model.intent="lookup"
    lab.model.reply=FORGED
    lab.model.answers["回归评测"]=dict(scores=[dict(itemId="refund",status="pass",reason="测试")])
    lab.model.answers["模拟工具"]=dict(content=[dict(type="text",text=expected)],isError=False)
    def respond(body):
        lab.model.tool=body["model"]==BACKUP.split("/")[1]
        return expected if lab.model.tool else FORGED
    lab.model.answers["回执校验步骤"]=respond
    run=lab.turn(key)["runId"]
    detail=lab.wait(run)
    assert detail["request"]["status"]=="succeeded", detail["request"].get("error")
    assert detail["request"]["outputs"][0]["text"]==expected
    assert len(tool.calls)==1 and FORGED not in json.dumps(detail,ensure_ascii=False)
    first=next(d for d in detail["calls"] if d["type"]=="mcp")
    node=first["nodeId"]
    baseline=documents(lab.rt)
    assert len(baseline)==1 and key not in str(baseline)
    change=dict(objectKind="prompt",nodeId=node,fieldPath="instruction",after="回执校验步骤，核对本轮单号")
    task=create(lab,change,cases=[dict(runId=run)])
    row=until(lab,"/repairs/"+task["repairId"],{"completed"})
    case=replay(lab,row["candidateId"],run,[dict(nodePath=[node])])
    for side in (case["baseline"],case["candidate"]):
        assert not side.get("error"),side.get("error")
        assert side["outputs"][0]["text"]==expected
        calls=[d for d in side["decisions"] if d["nodeId"]==node]
        assert [d["targetId"] for d in calls if d["type"]=="llm"]==[PRIMARY.split("/")[1],BACKUP.split("/")[1],BACKUP.split("/")[1]]
        assert calls[0]["error"]["code"]=="MCP_CALL_REQUIRED"
        assert [d["resultSource"] for d in calls if d["type"]=="mcp"]==["simulated"]
        assert all(d["nodeId"]!="answer" for d in side["decisions"])
    assert FORGED not in json.dumps([case,lab.model.posts],ensure_ascii=False)
    assert len(tool.calls)==1 and documents(lab.rt)==baseline
    repeated=lab.wait(lab.turn(key)["runId"])["request"]
    assert repeated["status"]=="failed" and repeated["error"]["code"]=="MCP_OPERATION_CONFIRMED",repeated.get("error")
    assert len(tool.calls)==1 and documents(lab.rt)==baseline
    print("已发布 Agent 受理、自动和手动回放、同键重提均通过。原业务实收 1 笔，回放未写业务台账。")


def run():
    with tool_lab() as lab:
        interactive(*lab)
    with closing(AuthoringFixture()) as tool, Lab(seed=False) as lab:
        published(lab,tool)

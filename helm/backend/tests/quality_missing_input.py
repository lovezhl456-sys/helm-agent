"""固定识别为退款查单，核对本轮无订单号时的实际选边、HTTP 派发与回放。"""
import json

from agent_workspace import graph
from quality_support import Lab, uid
from quality_us2 import policy, publish
from quality_us4 import CHANGES, create, until


def provision(lab, binding="text", source="{{question}}"):
    def add(path,body):
        status,result=lab.rt.api("POST",path,body,uid())
        assert status==201,(path,status,result)
        return result

    api=uid()
    definition={"name":"按本轮订单查退款","method":"GET","url":lab.model.url+"/lookup/{order}",
                "auth":{"mode":"none"},"timeoutMs":3000,
                "inputs":[{"name":"order","in":"path","type":"string","target":"order","required":True}],
                "outputs":[{"name":"state","type":"string","path":"status","required":True}]}
    add("/http-apis",{"id":api,"definition":definition})
    flow=graph("查订单退款","退款状态 {{apiResult.state}}")
    flow["nodes"] += [
        {"id":"extract","type":"text","name":"提取本轮订单号","x":130,"y":10,
         "config":{"operation":"orderId","source":source}},
        {"id":"lookup","type":"api","name":"查询退款接口","x":280,"y":10,
         "config":{"apiId":api,"bindings":{"order":{"source":"variable","path":binding}}}}]
    flow["edges"]=[{"id":a+"_"+b,"from":a,"port":"next","to":b} for a,b in
                   [("in","extract"),("extract","lookup"),("lookup","out")]]
    refund=add("/workflows",{"graph":flow})["id"]
    review=add("/workflows",{"graph":graph("转专员","转专员受理")})["id"]
    lab.agent=lab.new_agent({"flows":[
        {"workflowId":refund,"intent":"refund_status","priority":10,"description":"查询指定订单的退款状态"},
        {"workflowId":review,"intent":"manual_review","priority":20,"description":"要求转专员核对",
         "rule":{"kind":"rule","priority":80,"field":"question","op":"contains","value":"转专员"}}]})
    lab.release=lab.register(lab.agent)
    lab.model.intent="refund_status"
    lab.model.reply="请提供本次要查询的订单编号。"
    return api,refund,review


def inspect_route(steps,edge_ids,expected):
    join=next(x for x in steps if x["nodeId"]=="join")["output"]
    assert join["intent"]=="refund_status",join
    decision=join["routeDecision"]
    assert decision["kind"]==expected and decision["edgeId"] in edge_ids,decision
    if expected=="default":
        gap=decision["missingInput"]
        assert gap["code"]=="MISSING_PATH_INPUT" and gap["field"]=="order",gap
        assert not any(s["type"] in ("flowInput","text","api","flowReturn") and
                       s["status"]=="succeeded" for s in steps)
    else:
        assert "missingInput" not in decision
    return decision


def turn(lab,resources,session,message,expected,order=None):
    api,refund,review=resources
    start=len(lab.model.reads)
    item=lab.turn(message,session=session)
    detail=lab.wait(item["runId"])
    req=detail["request"]
    assert req["status"]=="succeeded",(message,req.get("error"),lab.model.reads[start:])
    decision=inspect_route(detail["steps"],detail["takenEdges"],expected)
    assert req["outputs"][0]["text"]
    if expected=="default":
        route=lab.rt.node(item["runId"],"join")["routing"]
        assert any(edge.get("intentMatched") and not edge["matched"] and
                   edge["missingInput"]==decision["missingInput"] for edge in route["checked"]),route
    else:
        assert decision["workflow"]["workflowId"]==(refund if expected=="intent" else review),decision
    calls=[c for c in detail["calls"] if c["type"]=="api"]
    assert lab.model.reads[start:]==(["/lookup/"+order] if order else []),(message,lab.model.reads)
    assert len(calls)==int(bool(order)),calls
    if order:
        assert calls[0]["targetId"]==api and calls[0]["result"]["mapped"]["state"]=="accepted"
        extracted=next(x for x in detail["steps"] if x["type"]=="text" and x["status"]=="succeeded")
        assert extracted["output"]["text"]==order,extracted
    return item["runId"]


def replay(lab,expected):
    lab.model.answers["回归评测"]={"scores":[{"itemId":"refund","status":"pass","reason":"核对实际连线"}]}
    baseline_reads=list(lab.model.reads)
    job=create(lab,CHANGES[1],cases=[{"runId":rid} for rid in expected])
    done=until(lab,"/repairs/"+job["repairId"],{"completed"})
    base="/replays/"+done["batchIds"][0]
    batch=until(lab,base,{"completed"})
    seen=set()
    for case in batch["cases"]:
        detail=lab.call("GET",base+"/cases/"+case["caseId"])
        run_id=detail["originalRunId"]
        seen.add(run_id)
        for side in ("baseline","candidate"):
            data=detail[side]
            assert not data.get("error"),data.get("error")
            inspect_route(data["steps"],data["edgeIds"],expected[run_id])
            calls=[record for record in data["decisions"] if record["type"]=="api"]
            assert [record["resultSource"] for record in calls]==(["history"] if expected[run_id]=="intent" else [])
    assert seen==set(expected) and lab.model.reads==baseline_reads
    return 2*len(seen)


def debug_session(lab):
    base=f"/agents/{lab.agent}/sessions"
    status,session=lab.rt.api("POST",base,{"id":uid()})
    assert status==201,session
    path=base+"/"+session["id"]+"/turns"
    before=len(lab.model.reads)
    for message,expected in [("查一下 A1024 的退款","intent"),("现在到账了吗","default")]:
        code,turn=lab.rt.api("POST",path,{"id":uid(),"message":message})
        assert code==202,turn
        state=lab.rt.wait(turn["runId"])
        assert state["run"]["status"]=="succeeded",state.get("error")
        route=lab.rt.node(turn["runId"],"join")["routing"]
        assert route["kind"]==expected and route["selectedEdgeId"] in state["takenEdges"],route
    assert lab.model.reads[before:]==["/lookup/A1024"]


def run():
    with Lab(seed=False) as lab:
        resources=provision(lab)
        publish(lab)
        policy(lab,repairMode="auto",gates=[{"itemId":"refund","mode":"observe"}],
               replayTargets=[{"resourceId":resources[0],"revision":1,"access":"read"}])
        session=uid()
        first=turn(lab,resources,session,"查 A1024 的退款","intent","A1024")
        follow=turn(lab,resources,session,"那现在到账了么？","default")
        assert any("A1024" in str(req["messages"][1:-1]) for req in lab.model.posts
                   if "候选意图" in req["messages"][0]["content"])
        turn(lab,resources,session,"请改查 B3072 的退款","intent","B3072")
        turn(lab,resources,uid(),"退款到哪儿了？","default")
        rule=turn(lab,resources,session,"退款转专员","rule")
        turn(lab,resources,session,"A1033 退款也转专员","rule")
        assert lab.model.reads==["/lookup/A1024","/lookup/B3072"]
        sides=replay(lab,{first:"intent",follow:"default",rule:"rule"})
        debug_session(lab)
        alternate=provision(lab,"nodes.extract.text","{{text}}")
        other=uid()
        turn(lab,alternate,other,"查 A1024 的退款","intent","A1024")
        turn(lab,alternate,other,"退款还要多久？","default")
        assert not lab.model.writes
        return {"onlineTurns":8,"debugTurns":2,"replaySides":sides,"localLookupPaths":lab.model.reads}


if __name__=="__main__":
    print(json.dumps(run(),ensure_ascii=False))

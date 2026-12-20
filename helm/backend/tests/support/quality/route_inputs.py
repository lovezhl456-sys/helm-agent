"""构造并检查意图已命中但必填参数缺失的请求。"""
from tests.support.agent_workspace import graph
from tests.support.identity import uid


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

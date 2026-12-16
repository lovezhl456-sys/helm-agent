"""以隔离业务调用为起点，校验三路证据归并。"""
import sqlite3
import json
from quality_support import Lab, uid
from quality_us2 import policy
from runtime_support import await_value


def event(operation, state, version, **extra):
    return {"eventId": uid(), "actionType": "refund", "operationId": operation,
            "occurredAt": f"2026-12-01T00:00:{version:02d}Z", "sourceVersion": version,
            "payload": {"status": state, "orderId": "A-101"}, **extra}


def inject_call(lab, turn, operation):
    # 将预先录制的隔离调用附到指定质量请求，不向外部提交退款。
    callee = {"agentId": lab.agent, "runId": turn["runId"], "parentId": turn["runId"],
              "id": uid(), "callId": uid(), "attemptId": uid(), "type": "api",
              "status": "succeeded", "targetId": "fixture-refund", "nodeId": "pay",
              "selectedAttempt": True, "resultSource": "executed", "input": {},
              "operationId": operation, "result": {"operationId": operation, "status": "accepted"}}
    if getattr(lab.rt, "mydb", None):
        from mysql_support import dbsql
        assert lab.rt.mydb.startswith("qa_") and lab.rt.port not in (8080, 18080)
        fields = [f"CONVERT(0x{x.encode().hex()} USING utf8mb4)"
                  for x in (callee["id"], lab.agent, turn["runId"], json.dumps(callee))]
        dbsql("INSERT INTO quality_calls(id,agent_id,parent_id,state,revision,created_ms,updated_ms,doc) "
              "VALUES({},{},{},'succeeded',1,1,1,{})".format(*fields), lab.rt.mydb)
        return
    with sqlite3.connect(lab.rt.dir / "workflows.sqlite3") as c:
        c.execute("INSERT INTO quality_calls(id,agent_id,parent_id,state,revision,created_ms,updated_ms,doc) VALUES(?,?,?,'succeeded',1,1,1,?)",
                  (callee["id"],lab.agent,turn["runId"],json.dumps(callee)))


def query_mapping(lab):
    """用已有接口管理登记的临时 GET，验证补查和到期停止。"""
    api_id = uid()
    definition = {"name": "隔离退款回执", "url": lab.model.url + "/receipt", "method": "GET",
        "auth":{"mode":"none"}, "inputs":[{"name":"operationId","in":"query","type":"string","target":"op"}],
        "outputs":[{"name":"status","type":"string","path":"status"},
                   {"name":"operationId","type":"string","path":"operationId"}]}
    code, asset = lab.rt.api("POST","/http-apis",{"id":api_id,"definition":definition})
    assert code == 201, asset
    mapping = {"actionType":"refund","targetId":"fixture-refund","operationIdPath":"operationId","statusPath":"status",
        "queryApiId":api_id,"queryApiRevision":asset["revision"],"deadlineSec":120,"intervalSec":60,
        "statusMap":{"accepted":"pending","credited":"succeeded"},"allowedSources":["node","query","callback"]}
    policy(lab,outcomeMappings=[mapping])
    turn = lab.turn(session=uid())
    lab.wait(turn["runId"])
    inject_call(lab,turn,"REFUND-1")
    url = f"/outcomes?agentId={lab.agent}&runId={turn['runId']}"
    row = await_value(lambda: lab.call("GET", url)["items"], lambda rows: len(rows)==1)[0]
    assert row["status"] == "pending", row
    lab.model.state = "credited"
    body = {"expectedRevision":row["revision"],"reason":"隔离补查"}
    request = "/outcomes/"+row["outcomeId"]+"/queries"
    key = uid()
    first=lab.call("POST",request,body,key=key)
    assert lab.call("POST",request,body,key=key)["queryId"] == first["queryId"]
    done=await_value(lambda:lab.call("GET",url)["items"][0],lambda item:item["status"]=="succeeded")
    assert sum(e["source"]=="query" for e in done["events"])==1, done
    lab.call("POST",request,{"expectedRevision":done["revision"]},code=409)
    lab.call("POST",f"/agents/{lab.agent}/outcome-events",event("REFUND-1","credited",4),source=True)
    assert len(lab.call("GET",url)["items"])==1
    policy(lab,outcomeMappings=[{**mapping,"deadlineSec":1}])
    turn = lab.turn(session=uid())
    lab.wait(turn["runId"])
    inject_call(lab,turn,"REFUND-2")
    await_value(lambda:lab.call("GET",f"/outcomes?agentId={lab.agent}&runId={turn['runId']}")["items"],
                lambda rows:rows and rows[0]["status"]=="unknown")
    lab.call("POST",f"/agents/{lab.agent}/outcome-events",event("REFUND-2","credited",4),source=True)
    assert lab.call("GET",f"/outcomes?agentId={lab.agent}&runId={turn['runId']}")["items"][0]["status"]=="succeeded"


def run():
    with Lab() as lab:
        policy(lab, outcomeMappings=[{"actionType": "refund", "targetId": "fixture-refund",
              "operationIdPath": "operationId", "statusPath": "status", "allowedSources": ["fixture"],
              "statusMap": {"accepted": "pending", "credited": "succeeded", "refused": "failed"}}])
        path = f"/agents/{lab.agent}/outcome-events"
        marker = event("R-1","credited",3)
        lab.call("POST",path, marker, source=False,code=403)
        original = lab.call("POST",path,marker,source=True)
        assert original["status"]=="unmatched"
        lab.call("POST",path,event("R-1","credited",4,simulated=True),source=True,code=403)
        duplicate = lab.call("POST",path,marker,source=True)
        assert duplicate["duplicate"]
        lab.call("POST",path,{**marker, "payload":{"status":"refused"}},source=True,code=409)
        turn = lab.turn()
        lab.wait(turn["runId"])
        inject_call(lab,turn,"R-1")
        inject_call(lab,turn,"R-2")
        url = "/outcomes?agentId=" + lab.agent
        items = await_value(lambda:lab.call("GET",url)["items"], lambda rows:len(rows)==2)
        by_id = {x["operationId"]:x for x in items}
        assert by_id["R-1"]["status"]=="succeeded" and by_id["R-2"]["status"]=="pending", items
        lab.call("POST",path,event("R-1","accepted",1),source=True)
        assert lab.call("GET",url+"&outcomeId="+by_id["R-1"]["outcomeId"])["items"][0]["status"]=="succeeded"
        lab.call("POST",path,event("R-1","refused",3),source=True)
        assert lab.call("GET",url+"&outcomeId="+by_id["R-1"]["outcomeId"])["items"][0]["status"]=="conflict"
        lab.call("POST", "/outcomes/"+by_id["R-2"]["outcomeId"]+"/queries",
                 {"expectedRevision":by_id["R-2"]["revision"],"url":"http://127.0.0.1:1"},code=422)
        query_mapping(lab)
        print("US3 回执来源、主动补查、超期补证、冲突、乱序、作用域与同单多笔通过")


if __name__ == "__main__":
    run()

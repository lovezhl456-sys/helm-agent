"""在临时库中构造业务事件与调用凭证。"""
import sqlite3
import json
from tests.support.identity import uid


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
        from tests.support.mysql_support import dbsql
        assert lab.rt.mydb.startswith("qa_") and lab.rt.port not in (8080, 18080)
        fields = [f"CONVERT(0x{x.encode().hex()} USING utf8mb4)"
                  for x in (callee["id"], lab.agent, turn["runId"], json.dumps(callee))]
        dbsql("INSERT INTO quality_calls(id,agent_id,parent_id,state,revision,created_ms,updated_ms,doc) "
              "VALUES({},{},{},'succeeded',1,1,1,{})".format(*fields), lab.rt.mydb)
        return
    with sqlite3.connect(lab.rt.dir / "workflows.sqlite3") as c:
        c.execute("INSERT INTO quality_calls(id,agent_id,parent_id,state,revision,created_ms,updated_ms,doc) VALUES(?,?,?,'succeeded',1,1,1,?)",
                  (callee["id"],lab.agent,turn["runId"],json.dumps(callee)))

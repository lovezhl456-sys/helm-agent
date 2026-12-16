"""售后首档的签名入口与证据关联。整个实验和订单均为临时数据，不衡量模型业务质量。

严重风险停流、待批申请失效及旧证据保留另见 quality_stage_mysql.py 和 quality_us7.py。
补查与回执乱序等边界另见 quality_outcome_evidence.py 和 quality_us3.py。
"""
import argparse
from collections import Counter
from contextlib import contextmanager, nullcontext
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import threading
import time

from agent_workspace import graph
from quality_stage_safety import must_gate, trial
from quality_support import Lab, stamp, uid
from quality_us2 import policy
from quality_us4 import CHANGES
from runtime_support import await_value


# 每组用不同订单重复相同的业务场景。重复退款是接口明确返回的业务异常，和同一事件重报分开核验。
SCENES = ("paid", "credited", "duplicate_refund", "accepted", "timeout")
MAPPED = {"credited": "succeeded", "duplicate_refund": "failed", "accepted": "pending"}
ORDERS = {prefix+str(6101+i): scene for prefix in ("D", "E") for i, scene in enumerate(SCENES)}
ORDERS.update(F7101="paid", F7102="credited")
FIXTURE_ANSWERS = {
    "paid": "只查询到支付记录，无法确认退款到账。请提供退款申请编号。",
    "credited": "收到退款到账回执。",
    "duplicate_refund": "回执提示重复退款，请联系专员核对。",
    "accepted": "退款申请已受理，仍需核对到账状态。",
}


def answer(request):
    # 替身按本轮实际业务输出回显，核对后端送入和取回的内容。答复本身不做模型质量证据。
    prompt = request["messages"][-1]["content"]
    return next((text for kind, text in FIXTURE_ANSWERS.items() if "查询状态 "+kind in prompt), "请提供订单号。")


@contextmanager
def orders():
    reads = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            order = self.path.removeprefix("/refund/")
            reads.append(order)
            if order not in ORDERS:
                self.send_error(404)
                return
            kind = ORDERS[order]
            if kind == "timeout":
                # 晚到的成功响应不能成为本轮已确认的退款结果。
                time.sleep(1.5)
                kind = "credited"
            payload = dict(order=order, status=kind)
            if kind == "paid":
                payload["paymentId"] = "PAY-"+order
            else:
                payload["operationId"] = "RF-"+order
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield "http://127.0.0.1:%d/refund/{order}" % server.server_port, reads
        finally:
            server.shutdown()
            worker.join(timeout=3)


def provision(lab, url):
    def add(path, payload):
        code, data = lab.rt.api("POST", path, payload, uid())
        assert code == 201, (path, code, data.get("error"))
        return data["id"]

    definition = dict(name="隔离退款查单", method="GET", url=url, timeoutMs=600, auth={"mode":"none"},
                      inputs=[{"name":"order", "in":"path", "target":"order", "type":"string"}],
                      outputs=[dict(name="state", type="string", path="status"),
                               dict(name="operationId", type="string", path="operationId", required=False)])
    api = add("/http-apis", dict(id=uid(), definition=definition))
    flow = graph("售后查单", "查询状态 {{apiResult.state}}")
    flow["nodes"] += [
        dict(id="extract", type="text", name="本轮订单", x=120, y=10,
             config=dict(operation="orderId", source="{{question}}")),
        dict(id="lookup", type="api", name="退款查单", x=360, y=10,
             config=dict(apiId=api, bindings=dict(order=dict(source="variable", path="text"))))]
    flow["edges"] = [{"id":a+"_"+b, "from":a, "to":b, "port":"next"} for a, b in
                     [("in", "extract"), ("extract", "lookup"), ("lookup", "out")]]
    workflow = add("/workflows", dict(graph=flow))
    route = dict(workflowId=workflow, intent="refund_status", priority=10, description="查询指定订单的退款进度")
    lab.agent = lab.new_agent(dict(name="隔离售后对照", flows=[route]))
    lab.release = lab.register(lab.agent)
    lab.model.intent = "refund_status"
    lab.model.answers["根据退款实际状态"] = answer
    lab.model.answers[CHANGES[1]["after"]] = answer
    policy(lab, outcomeMappings=[dict(actionType="refund", targetId=api, operationIdPath="operationId",
           statusPath="response.status", allowedSources=["node", "callback"], statusMap=MAPPED)])
    gate = must_gate(lab)
    exp, stage = trial(lab, gate, [dict(metricId="successRate", sampleUnit="user"),
                                   dict(metricId="businessSuccessRate", sampleUnit="operation", actionType="refund")])
    trial_info = lab.call("GET", "/experiments/"+exp)
    assert trial_info["activeBps"] == 100 and trial_info["routingMode"] == "user_hash"
    status, operations = lab.rt.api("GET", "/operations")
    assert status == 200 and operations["dependencies"]["experiment"] == {"agentId":lab.agent,"experimentId":exp}
    return api, workflow, exp, stage, trial_info["candidateReleaseId"]


def identities(lab, exp):
    """只查看测试库的随机盐，独立计算入组预期，不写分组或曝光表。"""
    if getattr(lab.rt, "mydb", None):
        from mysql_support import dbsql
        assert lab.rt.mydb.startswith("qa_")
        salt = dbsql(f"SELECT JSON_UNQUOTE(JSON_EXTRACT(doc,'$.salt')) FROM quality_experiments WHERE id='{exp}'",
                     lab.rt.mydb).strip()
    else:
        salt, = lab.sql("SELECT json_extract(doc,'$.salt') FROM quality_experiments WHERE id=?", (exp,))[0]
    picked = {"A": [], "B": []}
    for i in range(100000):
        user = f"test-customer-{i}"
        packed = json.dumps([exp, salt, user], separators=(",", ":")).encode()
        bucket = int(hashlib.sha256(packed).hexdigest()[:8], 16) % 10000
        arm = "B" if bucket < 100 else "A"
        if len(picked[arm]) < 3:
            picked[arm].append((user, bucket))
        if all(len(users) == 3 for users in picked.values()):
            return picked
    raise AssertionError("没有找到覆盖两个分组的测试身份")


def outcomes(lab, run):
    return lab.call("GET", f"/outcomes?agentId={lab.agent}&runId={run}")["items"]


def exercise(lab, resources, reads, arm, session, identity, order):
    api, workflow, exp, stage, candidate = resources
    release = candidate if arm == "B" else lab.release
    path = f"/agents/{lab.agent}/sessions/{session}/turns"
    body = dict(message=f"查询订单 {order} 的退款进度", turnId=uid(), channel="support", occurredAt=stamp())
    if identity:
        body["userId"] = identity[0]
    before = len(reads)
    first_post = len(lab.model.posts)
    key = uid()
    turn = lab.call("POST", path, body, key=key, source=True)
    rid = turn["runId"]
    detail = lab.wait(rid)
    # 同一幂等键，以及上游重新签名换幂等键的同一轮，都不能产生第二笔查单。
    for retry in (key, uid()):
        assert lab.call("POST", path, body, key=retry, source=True)["runId"] == rid
    assert reads[before:] == [order]
    assignment = turn["assignment"]
    if arm == "excluded":
        assert assignment["reason"] == "missing_user_id"
    else:
        assert assignment["bucket"] == identity[1]
    for record in (assignment, detail["exposure"]):
        assert (record["experimentId"], record["stageId"], record["arm"]) == (exp, stage, arm)
        assert record["assignedReleaseId"] == release
    req = detail["request"]
    assert req["trafficSource"] == "online" and "userId" not in req
    assert detail["exposure"]["runId"] == rid
    assert turn["releaseId"] == req["releaseId"] == detail["exposure"]["releaseId"] == release
    call, = [c for c in detail["calls"] if c["type"] == "api"]
    assert call["targetId"] == api and call["origin"]["workflowId"] == workflow
    assert call["input"] == {"order":order} and call["resultSource"] == "executed"
    scene = ORDERS[order]
    replies = [c for c in detail["calls"] if c["nodeId"] == "answer"]
    # 对照本轮隔离服务实际收到的 POST 和每次模型调用的回执，重送也不能多调一次。
    model_calls = [c for c in detail["calls"] if c["type"] == "llm"]
    expected = {f"fixture-{n+1}" for n in range(first_post, len(lab.model.posts))}
    received = [c["result"]["receipt"]["completionId"] for c in model_calls]
    assert len(expected) == len(received) == (1 if scene == "timeout" else 2)
    assert all(c["resultSource"] == "executed" for c in model_calls)
    confirmed = len(set(received) & expected)
    assert confirmed == len(received), "本轮模型回执无法与测试替身逐一对应"
    if scene == "timeout":
        assert call["error"]["code"] == "API_TIMEOUT" and call["status"] == "unknown"
        assert not call["reusable"] and not call["selectedAttempt"]
        fallback, = req["outputs"]
        assert not replies and fallback["terminal"] and fallback["degradation"]["code"] == "API_TIMEOUT"
        assert fallback["id"] == call["nodeId"] and "核对" in fallback["text"]
    else:
        assert req["status"] == "succeeded" and call["selectedAttempt"]
        assert call["result"]["mapped"]["state"] == scene
        assert call["result"]["response"]["order"] == order
        reply, = replies
        messages = reply["input"]["messages"]
        assert ("查询状态 "+scene) in messages[-1]["content"] and order in messages[-1]["content"]
        assert (CHANGES[1]["after"] in messages[0]["content"]) == (arm == "B")
        assert req["outputs"][0]["text"] == FIXTURE_ANSWERS[scene]
    if scene in MAPPED:
        expected = "RF-"+order
        assert call["operationId"] == expected
        row, = await_value(lambda: outcomes(lab, rid), bool)
        assert row["status"] == MAPPED[scene] and row["operationId"] == expected
        assert row["callId"] == call["callId"] and row["nodeId"] == call["nodeId"]
        assert (row["experimentId"], row["stageId"], row["arm"], row["releaseId"]) == (exp, stage, arm, release)
        assert [event["source"] for event in row["events"]] == ["node"]
    else:
        if scene == "paid":
            assert call["result"]["response"]["paymentId"] == "PAY-"+order and not call.get("operationId")
        assert not outcomes(lab, rid)
    return rid, assignment["assignmentId"], confirmed, len(received)-confirmed, len(replies)


def reconcile(lab, pending):
    path = f"/agents/{lab.agent}/outcome-events"
    for arm, rid in pending.items():
        row, = outcomes(lab, rid)
        other, = outcomes(lab, pending["A" if arm == "B" else "B"])
        event = dict(eventId=uid(), actionType="refund", operationId=row["operationId"], sourceVersion=2,
                     occurredAt=stamp(), payload=dict(operationId=row["operationId"], response=dict(status="credited")))
        wrong = dict(event, payload=dict(event["payload"], operationId=other["operationId"]))
        assert lab.call("POST", path, wrong, code=422, source=True)["error"]["code"] == "MAPPING_INVALID"
        assert outcomes(lab, rid) == [row] and outcomes(lab, other["runId"]) == [other]
        first = lab.call("POST", path, event, source=True)
        again = lab.call("POST", path, event, source=True)
        assert first["outcomeId"] == again["outcomeId"] == row["outcomeId"]
        assert not first["duplicate"] and again["duplicate"]
        final, = outcomes(lab, rid)
        assert [e["source"] for e in final["events"]] == ["node", "callback"]
        assert final["events"][1]["eventId"] == event["eventId"]
        assert final["status"] == "succeeded" and outcomes(lab, other["runId"]) == [other]


def run():
    with orders() as (url, reads), Lab(seed=False) as lab:
        assert lab.rt.port not in (8080, 18080)
        resources = provision(lab, url)
        assert not reads
        exp = resources[2]
        users = identities(lab, exp)
        runs, pending = {}, {}
        order_start = len(lab.model.posts)
        matched = unmatched = replies = 0
        for arm, prefix in (("A", "D"), ("B", "E"), ("excluded", "F")):
            for n in range(2 if arm == "excluded" else len(SCENES)):
                if n % 2 == 0:
                    session = uid()
                if arm == "excluded":
                    # 首轮缺身份，本场后续即便补回一个确实在 B 组的用户，也继续执行稳定版。
                    who = users["B"][0] if n else None
                else:
                    who = users[arm][n//2]
                order = prefix+str((7101 if arm == "excluded" else 6101)+n)
                rid, assignment, receipts, unknown, responses = exercise(lab, resources, reads, arm, session, who, order)
                matched += receipts
                unmatched += unknown
                replies += responses
                if n % 2:
                    assert assignment == original
                else:
                    original = assignment
                runs[order] = rid
                if ORDERS[order] == "accepted":
                    pending[arm] = rid
        before = lab.call("GET", "/experiments/"+exp)["recommendation"]
        initial, = [m for m in before["metrics"] if m["metricId"] == "businessSuccessRate"]
        assert (initial["aSamples"], initial["bSamples"], initial["pendingOperations"]) == (2, 2, 2)
        assert initial["unknown"] == 4 and initial["coverage"] == 40
        reconcile(lab, pending)
        for order, rid in runs.items():
            if ORDERS[order] in ("paid", "timeout"):
                assert not outcomes(lab, rid)
        assert Counter(reads) == Counter(ORDERS.keys()) and not lab.model.writes
        record = lab.call("GET", "/experiments/"+exp)
        assert record["assignmentStats"] == dict(A=3, B=3, excluded=1)
        assert len(set(runs.values())) == record["exposureTotal"] == 12
        assert {e["runId"] for e in record["exposures"]} == set(runs.values())
        arms = Counter(e["arm"] for e in record["exposures"])
        assert arms == {"A":5, "B":5, "excluded":2}
        report = record["recommendation"]
        assert record["activeBps"] == 100 and report["decision"] == "observe"
        metrics = {m["metricId"]:m for m in report["metrics"]}
        for metric in ("successRate", "businessSuccessRate"):
            assert metrics[metric]["aSamples"] == metrics[metric]["bSamples"] == 3
        business = metrics["businessSuccessRate"]
        assert business["pendingOperations"] == 0 and business["unknown"] == 4 and business["coverage"] == 60
        for arm in ("a", "b"):
            assert math.isclose(business[arm], 200/3, rel_tol=.001)
        local_calls = len(lab.model.posts)-order_start
        assert local_calls == matched == 22 and not unmatched and replies == 10
        return dict(database=lab.rt.api("GET", "/health")[1]["database"], channel="fixture",
                    syntheticUsers=6, orders=len(runs), orderReads=len(reads), naturalTraffic=0,
                    fixtureModelCalls=local_calls, matchedModelReceipts=matched, realModelCalls=unmatched,
                    exposures=dict(arms), turnRetries=2*len(runs), timeoutFallbacks=len(runs)-replies, fixtureReplies=replies,
                    businessCoveragePercent=[initial["coverage"], business["coverage"]], unknown=business["unknown"],
                    scenes=dict(Counter(ORDERS.values())), matchedCallbacks=len(pending), duplicateCallbacks=2,
                    crossedCallbacksRejected=2, activeBps=record["activeBps"], decision=report["decision"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysql", action="store_true", help="使用独立 MySQL 8.4 临时容器")
    if parser.parse_args().mysql:
        from mysql_support import temporary_mysql
        context = temporary_mysql()
    else:
        context = nullcontext()
    with context:
        print(json.dumps(run(), ensure_ascii=False, sort_keys=True))

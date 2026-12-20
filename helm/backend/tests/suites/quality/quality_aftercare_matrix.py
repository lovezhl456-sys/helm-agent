"""售后首档的签名入口与证据关联。整个实验和订单均为临时数据，不衡量模型业务质量。

严重风险停流、待批申请失效及旧证据保留另见 quality_stage_mysql.py 和 experiments.py。
补查与回执乱序等边界另见 quality_outcome_evidence.py 和 outcomes.py。
"""
import argparse
from collections import Counter
from contextlib import nullcontext
import hashlib
import json
import math
from tests.support.identity import stamp, uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.repairs import CHANGES
from tests.support.runtime_support import await_value
from tests.support.release.aftercare import SCENES, MAPPED, ORDERS, FIXTURE_ANSWERS, orders, provision, outcomes


def identities(lab, exp):
    """只查看测试库的随机盐，独立计算入组预期，不写分组或曝光表。"""
    if getattr(lab.rt, "mydb", None):
        from tests.support.mysql_support import dbsql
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
        from tests.support.mysql_support import temporary_mysql
        context = temporary_mysql()
    else:
        context = nullcontext()
    with context:
        print(json.dumps(run(), ensure_ascii=False, sort_keys=True))

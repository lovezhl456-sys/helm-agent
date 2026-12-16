"""R01 / R02 / R06。使用受信入口与回环 HTTP 接收器核对实际派发、重启、回归和乱序。"""
import argparse
import contextlib
import datetime
import json
from concurrent.futures import ThreadPoolExecutor

from agent_preprocessors import edge, node
from mysql_support import dbsql, temporary_mysql
from quality_support import Lab, uid
from quality_us2 import policy, publish
from quality_us4 import CHANGES, create, until

SCOPES = {"workflow": "vars", "message": "message", "session": "session"}


def save(lab, url, body):
    code, result = lab.rt.api("POST", url, body, uid())
    assert code == 201, (url, code, result)
    return result


def api_body(lab, method="POST", alias="lookupInfo"):
    write = method == "POST"
    return dict(id=uid(), definition=dict(
        name="测试查单" if not write else "测试提交", method=method, url=lab.model.url + "/fake-action",
        auth={"mode": "none"},
        inputs=[{"name": "order", "in": "body", "type": "string", "target": "order"}] if write else [],
        outputs=[dict(name="result", type="string", path="status")] if write else
                [dict(name=alias, type="object", path="$")]))


def workflow(lab, nodes, edges=None):
    if edges is None:
        edges = [edge(a["id"], b["id"]) for a, b in zip(nodes, nodes[1:])]
    return save(lab, "/workflows", {"graph": dict(version=1, name="测试订单处理", nodes=nodes, edges=edges)})["id"]


def register(lab, flows):
    selected = [dict(workflowId=wf, intent=name, priority=10+i, description="测试 " + name)
                for i, (name, wf) in enumerate(flows.items())]
    lab.agent = lab.new_agent(dict(name="测试订单助手", flows=selected))
    lab.release = lab.register(lab.agent)
    lab.model.intent = next(iter(flows))
    lab.model.reply = "本次处理结束"


def writer(ref, path):
    return node("send", "api", dict(apiId=ref, bindings={"order": dict(source="variable", path=path)}))


def variable(key, scope, value, name="order"):
    return node(key, "variable", dict(key=name, scope=scope, value=value))


def branch_graph(ref, scope, reverse=False, *, approve=True, second_write=False):
    path = SCOPES[scope] + ".order"
    branches = ["check" if approve else "correction", "other"]
    if reverse:
        branches.reverse()
    nodes = [node("input", "start"), variable("original", scope, "A1024"), variable("correction", scope, "B2048"),
             variable("other", scope, "C3072") if second_write else node("other", "prompt", dict(template="附加说明")),
             node("join", "merge"), writer(ref, path), node("out", "end", dict(template="{{apiResult.result}}"))]
    edges = [edge("input", "original"), edge("original", "correction"), edge("original", "other"),
             *[edge(b, "join") for b in branches], edge("join", "send"), edge("send", "out")]
    if approve:
        nodes.append(node("check", "human", dict(message="请核对本次订单 {{" + path + "}}")))
        edges.append(edge("correction", "check"))
    return nodes, edges


def start(lab):
    return lab.turn("请改为 B2048", session=uid(), userId="user-one")["runId"]


def pending(lab, rid):
    snap = lab.rt.wait(rid, {"waiting_approval", "failed", "succeeded"})
    assert snap["run"]["status"] == "waiting_approval", snap.get("error")
    preview = snap["pendingApproval"]
    assert 'B2048' in preview["prompt"] and 'POST' in preview["prompt"] and '修订 1' in preview["prompt"], preview
    return preview


def approved(lab, rid, preview, expected=None):
    before = len(lab.model.writes)
    ident = preview["approvalId"]
    assert lab.rt.decide(rid, ident, "approve")[0] == 200
    detail = lab.wait(rid)
    assert lab.rt.decide(rid, ident, "approve")[0] == 200
    writes = lab.model.writes[before:]
    if expected is None:
        assert detail["request"]["error"]["code"] == "APPROVAL_ACTION_CHANGED", detail["request"].get("error")
        assert not writes and not [c for c in detail["calls"] if c["type"] == "api"]
    else:
        assert detail["request"]["status"] == "succeeded", detail["request"].get("error")
        assert writes == [{"order": expected}], writes
    return detail


def check_replay(lab, rid, expected_alias=None):
    """原请求、基线和候选必须使用相同的顺序和作用域，回归不得再次派发写操作。"""
    before = list(lab.model.writes)
    publish(lab)
    policy(lab, repairMode="auto", gates=[dict(itemId="refund", mode="observe")])
    lab.model.answers["回归评测"] = {"scores": [dict(itemId="refund", status="pass", reason="测试用判定")]}
    task = create(lab, CHANGES[1], cases=[dict(runId=rid)])
    finished = until(lab, "/repairs/" + task["repairId"], {"completed"})
    path = "/replays/" + finished["batchIds"][0]
    report = until(lab, path, {"completed"})
    case = lab.call("GET", path + "/cases/" + report["cases"][0]["caseId"])
    for side in ("baseline", "candidate"):
        evidence = case[side]
        assert not evidence.get("error"), evidence.get("error")
        steps = {s["nodeId"].split("_n_")[-1]: s["output"] for s in evidence["steps"] if "output" in s}
        calls = [c for c in evidence["decisions"] if c["type"] == "api"]
        assert calls and all(c["resultSource"] == "history" for c in calls), [c.get("resultSource") for c in calls]
        assert steps["send"]["apiCall"]["request"]["parameters"] == {"order": "B2048"}
        if expected_alias:
            assert steps["lookup"][expected_alias]["order"] == "B2048"
            assert steps["lookup"]["apiResult"][expected_alias]["order"] == "ORDER-17"
        else:
            assert steps["join"]["vars"]["order"] == "B2048"
    assert lab.model.writes == before


def changed_amount(lab):
    """同一订单的金额或币种变化也须中止，连续两次确认则以最接近派发的实际批准为准。"""
    body = api_body(lab)
    for name in ("amount", "currency"):
        body["definition"]["inputs"].append({"name": name, "in": "body", "type": "string", "target": name})
    body["definition"]["inputs"].append({"name": "operator", "in": "header", "type": "string", "target": "X-Operator"})
    ref = save(lab, "/http-apis", body)["id"]
    send = writer(ref, "vars.order")
    send["config"]["bindings"].update(amount=dict(source="variable", path="vars.amount"),
                                      currency=dict(source="variable", path="vars.currency"),
                                      operator=dict(source="literal", value="private-header"))
    for key, value, repeat in [("amount", "20", False), ("currency", "USD", False), ("amount", "20", True)]:
        nodes = [node("s", "start"), variable("order", "workflow", "B2048"),
                 variable("amount", "workflow", "10", "amount"), variable("currency", "workflow", "CNY", "currency"),
                 node("check", "human", dict(message="核对退款")), variable("edit", "workflow", value, key)]
        if repeat:
            nodes.append(node("recheck", "human", dict(message="重新核对退款")))
        register(lab, {"fixture": workflow(lab, [*nodes, send, node("out", "end")])})
        before = list(lab.model.writes)
        rid = start(lab)
        if not repeat:
            preview = pending(lab, rid)
            assert "CNY" in preview["prompt"] and "10" in preview["prompt"] and "private-header" not in preview["prompt"]
            approved(lab, rid, preview)
            continue
        preview = lab.rt.wait(rid, {"waiting_approval"})["pendingApproval"]
        assert preview["prompt"] == "核对退款"
        assert lab.rt.decide(rid, preview["approvalId"], "approve")[0] == 200
        second = pending(lab, rid)
        assert '"amount":"20"' in second["prompt"] and "private-header" not in second["prompt"] and lab.model.writes == before
        assert lab.rt.decide(rid, second["approvalId"], "approve")[0] == 200
        assert lab.wait(rid)["request"]["status"] == "succeeded"
        assert lab.model.writes == before + [{"order": "B2048", "amount": "20", "currency": "CNY"}]


def approvals(lab, ref):
    # 6 个不同 Agent 在同一批中待审。重启前后核对每个审批预览和实际接收器调用次数。
    suspended = []
    for scope in SCOPES:
        for reverse in (False, True):
            register(lab, {"fixture": workflow(lab, *branch_graph(ref, scope, reverse))})
            before = len(lab.model.writes)
            rid = start(lab)
            preview = pending(lab, rid)
            assert len(lab.model.writes) == before
            approved(lab, rid, preview, "B2048")
            if scope == "workflow" and not reverse:
                check_replay(lab, rid)
            rid = start(lab)
            suspended.append((rid, pending(lab, rid)))
    before = len(lab.model.writes)
    lab.rt.end()
    lab.rt.start()
    for rid, preview in suspended:
        assert pending(lab, rid) == preview
        approved(lab, rid, preview, "B2048")
    assert len(lab.model.writes) == before + 6
    before = len(lab.model.writes)
    rid = start(lab)
    ident = pending(lab, rid)["approvalId"]
    assert lab.rt.decide(rid, ident, "reject")[0] == 200
    assert lab.wait(rid)["request"]["error"]["code"] == "APPROVAL_REJECTED"
    assert len(lab.model.writes) == before

    for scope in SCOPES:
        for reverse in (False, True):
            for changed in (False, True):
                register(lab, {"fixture": workflow(lab, *branch_graph(ref, scope, reverse, approve=False, second_write=changed))})
                before = len(lab.model.writes)
                rid = start(lab)
                detail = lab.wait(rid)
                assert detail["request"]["status"] == "succeeded", detail["request"].get("error")
                assert lab.model.writes[before:] == [{"order": "C3072" if changed else "B2048"}]
                step = next(s for s in detail["steps"] if s["nodeId"].endswith("_n_join"))
                note = lab.rt.node(rid, step["nodeId"])["node"]["note"]
                assert ("_n_other" if changed else "_n_correction") in note and "采用" in note and "覆盖" in note, note
            # 第二个实际写入应被合并，但不能拿第一个订单的审批派发另一个订单。
            register(lab, {"fixture": workflow(lab, *branch_graph(ref, scope, reverse, second_write=True))})
            rid = start(lab)
            approved(lab, rid, pending(lab, rid))
    changed_amount(lab)
    print("R01 通过三种变量、两种入边顺序、待审重启、金额与币种变化、重新确认、重复批准、冲突阻断及回归。", flush=True)


def legacy_alias(lab, alias):
    """模拟旧修订，只改隔离库中的测试接口，保留应用层现行校验。"""
    body = api_body(lab, "GET")
    old = save(lab, "/http-apis", body)
    old.pop("outputScope")
    old["outputs"][0]["name"] = alias
    definition = json.dumps(old, ensure_ascii=False)
    if getattr(lab.rt, "mydb", None):
        assert lab.rt.mydb.startswith("qa_")
        dbsql("UPDATE http_asset_versions SET definition=CONVERT(0x" + definition.encode().hex()
              + " USING utf8mb4) WHERE id='" + old["id"] + "' AND revision=1", lab.rt.mydb)
    else:
        lab.edit("UPDATE http_asset_versions SET definition=? WHERE id=? AND revision=1", (definition, old["id"]))
    return old["id"]


def aliases(lab, ref):
    legal = save(lab, "/http-apis", api_body(lab, "GET"))
    assert legal["outputScope"] == "apiResult"
    for name in ("session", "message", "system", "vars", "nodes", "_scopeWrites", "approved", "_approvedActions"):
        body = api_body(lab, "GET", name)
        for method, path in [("POST", "/http-apis"), ("PUT", "/http-apis/" + legal["id"])]:
            status, result = lab.rt.api(method, path, dict(body, revision=1), uid())
            assert status == 400 and result["error"]["path"] == "outputs[0].name", result
    for alias, scope, legacy in (("lookupInfo", "session", False), ("lookupInfo", "session", True),
                                 ("session", "session", True), ("message", "message", True),
                                 ("system", "session", True), ("_scopeWrites", "session", True)):
        read = legacy_alias(lab, alias) if legacy else legal["id"]
        nodes = [node("input", "start"), variable("set", scope, "B2048"),
                 node("lookup", "api", dict(apiId=read, bindings={})), writer(ref, scope + ".order"),
                 node("out", "end", dict(template="{{apiResult.result}}"))]
        register(lab, {"fixture": workflow(lab, nodes)})
        before = len(lab.model.writes)
        rid = start(lab)
        detail = lab.wait(rid)
        assert detail["request"]["status"] == "succeeded", detail["request"].get("error")
        assert lab.model.writes[before:] == [{"order": "B2048"}]
        out = next(s["output"] for s in detail["steps"] if s["nodeId"].endswith("_n_lookup"))
        assert out[scope]["order"] == "B2048" and out["apiResult"][alias]["order"] == "ORDER-17"
        if alias == "lookupInfo":
            assert ("lookupInfo" in out) == legacy
        elif alias == "session":
            check_replay(lab, rid, alias)
        else:
            assert out[alias] != out["apiResult"][alias]
    print("R02 新建与编辑拒绝保留输出，旧修订和回归保留命名空间，合法旧别名可继续使用。", flush=True)


def turns(lab, ref):
    remember = workflow(lab, [
        node("s", "start"), node("extract", "text", dict(operation="orderId", source="{{question}}")),
        variable("assign", "session", "{{text}}"), node("end", "end", dict(template="{{session.order}}"))])
    submit = workflow(lab, [node("s", "start"), writer(ref, "session.order"),
                            node("end", "end", dict(template="{{apiResult.result}}"))])
    register(lab, {"select_order": remember, "submit": submit})
    now = datetime.datetime.now(datetime.timezone.utc)
    def message(key, seconds=0, **extra):
        when = (now - datetime.timedelta(seconds=seconds)).isoformat(timespec="milliseconds")
        text = {"a":"查一下 A1024 的退款", "b":"请改查 B2048 的退款", "c":"提交我最后选中的订单"}
        return dict(turnId=key, message=text[key], channel="support", occurredAt=when, userId="test-user", **extra)
    def dispatch(sid, body, code=202):
        return lab.call("POST", f"/agents/{lab.agent}/sessions/{sid}/turns", body, code=code, source=True)
    def processed(sid, body):
        lab.model.intent = "submit" if body["turnId"] == "c" else "select_order"
        res = dispatch(sid, body)
        assert lab.wait(res["runId"])["request"]["status"] == "succeeded"
        return res["runId"]
    def rejected(sid, body, reason, code=409):
        before = (len(lab.model.posts), len(lab.model.writes))
        err = dispatch(sid, body, code)["error"]
        assert err["code"] == reason, err
        assert before == (len(lab.model.posts), len(lab.model.writes))
    def final(sid, **options):
        before = len(lab.model.writes)
        processed(sid, message("c", **options))
        assert lab.model.writes[before:] == [{"order": "B2048"}]

    a, b = message("a", 60), message("b", 5)
    sid = uid()
    first = processed(sid, a)
    processed(sid, b)
    assert dispatch(sid, a)["runId"] == first
    rejected(sid, dict(a, message="不同内容"), "IDEMPOTENCY_CONFLICT")
    final(sid)

    sid = uid()
    latest = processed(sid, b)
    lab.rt.end()
    lab.rt.start()
    rejected(sid, a, "TURN_OUT_OF_ORDER")
    assert dispatch(sid, b)["runId"] == latest
    assert processed(sid, dict(a, channel="other")) != latest
    final(sid)

    sid = uid()
    processed(sid, message("a", 2))
    rejected(sid, message("b", 2), "TURN_TIME_AMBIGUOUS")
    rejected(sid, message("b", 2, previousTurnId="stale"), "TURN_PREDECESSOR_MISMATCH")
    processed(sid, message("b", 2, previousTurnId="a"))
    final(sid)

    sid = uid()
    processed(sid, dict(message("a"), occurredAt="2026-12-15T00:00:00.001001Z"))
    processed(sid, dict(message("b"), occurredAt="2026-12-15T08:00:00.001002+08:00"))
    rejected(sid, dict(message("c"), occurredAt="2026-12-15T08:00:00.001001+08:00"), "TURN_OUT_OF_ORDER")
    rejected(sid, message("c", turnSequence=1), "TURN_SEQUENCE_MODE")
    processed(sid, dict(message("c"), occurredAt="2026-12-15T00:00:00.001003Z"))
    assert lab.model.writes[-1] == {"order": "B2048"}

    sid = uid()
    rejected(sid, message("b", turnSequence=2), "TURN_SEQUENCE_GAP")
    processed(sid, message("a", turnSequence=1))
    rejected(sid, message("b", turnSequence=1), "TURN_OUT_OF_ORDER")
    rejected(sid, message("b"), "INVALID_REQUEST", 400)
    lab.model.intent = "select_order"
    body = message("b", turnSequence=2)
    with ThreadPoolExecutor(3) as pool:
        runs = list(pool.map(lambda _: dispatch(sid, body)["runId"], range(3)))
    assert len(set(runs)) == 1
    lab.wait(runs[0])
    assert dispatch(sid, message("a", turnSequence=1))["runId"] != runs[0]
    rejected(sid, message("a", turnSequence=3), "IDEMPOTENCY_CONFLICT")
    final(sid, turnSequence=3)
    print("R06 首投晚到、同刻消息、跨渠道、重启、同轮重试与连续序号均通过。", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysql", action="store_true")
    parser.add_argument("groups", nargs="*", help="可选 approvals aliases turns，默认全跑")
    args = parser.parse_args()
    with temporary_mysql() if args.mysql else contextlib.nullcontext(), Lab(seed=False) as lab:
        assert lab.rt.port not in (8080, 18080)
        ref = save(lab, "/http-apis", api_body(lab))["id"]
        for name in args.groups or ["approvals", "aliases", "turns"]:
            {"approvals": approvals, "aliases": aliases, "turns": turns}[name](lab, ref)


if __name__ == "__main__":
    main()

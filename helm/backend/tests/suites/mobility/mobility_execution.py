"""013 AC-012。实际部署到临时 Java 引擎，运行五组多轮业务、真实函数和本机演示订单接收器。"""
import argparse
import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
from urllib.parse import parse_qs, urlsplit

from tests.support.workflow import check_api, node, edge
from tests.support.agent_workspace import graph
from tests.support.mobility import branch, cancel, complaint, configure as cfg, confirmation, dispatch, handoff
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.runtime_support import await_value


class Orders:
    """仅在本机临时端口生成报价及测试回执。记录所有到达的写请求，包括格式错误的请求。"""
    def __init__(self):
        outer = self
        self.ledger = {"A1024": 800, "B2048": 1200}
        self.quotes = {}
        self.arrivals = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def emit(self, code, data):
                raw = json.dumps(data).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                path = urlsplit(self.path)
                order = parse_qs(path.query).get("orderId", [""])[0]
                if path.path != "/quote" or order not in outer.ledger:
                    return self.emit(404, {})
                quote = {"orderId": order, "amountFen": outer.ledger[order], "quoteId": "test-" + uid()}
                outer.quotes[quote["quoteId"]] = quote
                self.emit(200, quote)

            def do_POST(self):
                outer.arrivals.append(None)
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.arrivals[-1] = payload
                prior = outer.quotes.get(payload.get("quoteId"))
                if self.path != "/sample-cancel" or prior is None or prior != payload:
                    return self.emit(409, {})
                del outer.quotes[payload["quoteId"]]
                self.emit(200, {"status": "test_received", "operationId": "test-receipt-" + uid()})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:" + str(self.server.server_port)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def quote_graphs(lab, client, orders):
    def register(name, method, path, ins, outs):
        def fields(items, inputs):
            for key, kind in items.items():
                place = {"in": "query" if method == "GET" else "body", "target": key} if inputs else {"path": key}
                yield dict(name=key, type=kind, required=True, **place)
        identity = uid()
        body = dict(name=name, method=method, url=orders.url + path, auth={"mode": "none"}, timeoutMs=3000,
                    inputs=list(fields(ins, True)), outputs=list(fields(outs, False)))
        check_api(lab, "POST", "/http-apis", {"id": identity, "definition": body}, 201)
        return identity

    fields = {"orderId": "string", "amountFen": "integer", "quoteId": "string"}
    quote_id = register("演示查价", "GET", "/quote", {"orderId": "string"}, fields)
    submit = register("演示确认回执", "POST", "/sample-cancel", fields, {"status": "string", "operationId": "string"})
    quote = dict(version=1, name="核实当次报价", nodes=[
        node("input", "start"), node("order", "text", {"operation": "orderId", "source": "{{question}}"}),
        node("read", "api", cfg.bind({"apiId": quote_id}, orderId="nodes.order.text")),
        node("quoted", "end", {"template": "{{nodes.read.apiResult}}"})],
        edges=[edge("input", "order"), edge("order", "read"), edge("read", "quoted")])
    validated = cfg.bind(cfg.cancellation_guard(client), original="question", session="session")
    write = cfg.bind({"apiId": submit}, **{k: "nodes.verify.result." + k for k in fields})
    confirm = dict(version=1, name="核对订单、报价和原文确认", nodes=[
        node("input", "start"), node("verify", "function", validated), node("submit", "api", write),
        node("test_receipt", "end", {"template": "已生成测试回执 {{apiResult.operationId}}，仅为演示，无实际扣费或取消。"}),
        node("clarify", "end", {"template": "请先核对唯一订单和当次报价，本轮没有提交取消。"})],
        edges=[edge("input", "verify"), cfg.edge("approved", "verify", "submit",
              {"kind": "rule", "field": "result.confirmed", "op": "eq", "value": True, "priority": 1}),
              cfg.edge("not-confirmed", "verify", "clarify", {"kind": "default"}), edge("submit", "test_receipt")])
    return {"cancellation_fee_preview": quote, "passenger_cancel": confirm}


def child(title, terminal, result):
    data = graph(title, result)
    data["nodes"][-1]["id"] = data["edges"][0]["to"] = terminal
    return data


def install(lab, workspace, scene, flows, recorder):
    flows = {**flows, **{spec["intent"]: cfg.review_graph(spec) for spec in getattr(scene, "EXTRA", [])}}
    refs, bindings = {}, []
    for index, (intent, body) in enumerate(flows.items(), 1):
        wf = check_api(lab, "POST", "/workflows", {"graph": body}, 201, uid())
        refs[wf["id"]] = intent
        bindings.append({"intent": intent, "description": body["name"], "workflowId": wf["id"], "priority": index})
    aid = lab.new_agent(dict(name="出行核对 " + scene.__name__, persona="只转述已取得的流程结果",
                             flows=bindings, preprocessors=cfg.GENERAL))
    policy = cfg.route_function(workspace, scene, scene.__name__, aid)
    info = check_api(lab, "GET", "/agents/" + aid)
    path = "/workflows/" + info["workflowId"]
    head = check_api(lab, "GET", path)
    master = cfg.edit_master(head["graph"], scene, refs, policy, recorder)
    if scene is cancel:
        cfg.remember_quote(master)
    saved = check_api(lab, "PUT", path, {"revision": head["revision"], "graph": master})
    return {"agent": aid, "workflow": info["workflowId"], "revision": saved["revision"], "refs": refs}


def strict_inputs():
    valid = {"orderId": "A1024", "amountFen": 800, "quoteId": "demo"}
    def allowed(text, quote=valid):
        return confirmation.confirm_quote({"original": text, "session": {"cancellationQuote": quote}})["confirmed"]
    assert allowed("确认取消 A1024，费用 8 元")
    assert allowed("我确认取消订单A1024，同意取消费8.00元。")
    for sample in ("确认取消A10248元", "确认取消 A1024，费用 8 元？", "我没说确认取消 A1024，费用 8 元",
                   "不要取消 A1024", "确认取消 A1024 和 B2048，费用 8 元", "确认取消 B2048，费用 8 元",
                   "确认取消 A1024，费用 8.01 元", "确认取消 A1024，费用 8.0001 元", "按刚才说的办"):
        assert not allowed(sample), sample
    assert not allowed("确认取消 A1024 8 元", {})
    assert not allowed("确认取消 A1024 8 元", dict(valid, quoteId=""))


def run(jar=None):
    strict_inputs()
    with Lab(seed=False, jar=jar) as lab, contextlib.closing(Orders()) as orders:
        assert lab.rt.port not in (8080, 8794)
        ws = cfg.Workspace(lab.rt.origin + "/api/model-ui/v1")
        recorder = cfg.receipt_function(ws)
        log = []

        def conversation(scene, installed):
            route = "/agents/" + installed["agent"] + "/sessions"
            sid = uid()
            check_api(lab, "POST", route, {"id": sid}, 201)
            path = route + "/" + sid + "/turns"
            previous = []

            def send(raw, facts, expected, terminal, *, angry=False, rewrite=None, new=False):
                nonlocal previous
                original_size = len(orders.arrivals)
                old = previous
                key = uid()
                body = {"message": raw, "id": key}
                data = {f: "none" for f in scene.FIELDS}
                data.update(relation="new" if not previous or new else "same")
                data.update(facts)
                feeling = {"label": "frustrated" if angry else "neutral", "intensity": "high" if angry else "low",
                           "reason": "使用隔离夹具的情绪标注"}
                lab.model.answers = {"你只改写": {"question": rewrite or raw}, "分析当前用户消息": feeling,
                                     scene.GUIDE.splitlines()[0]: data, "只转述已取得的流程结果": "已按演示流程提供核对方向。"}
                rid = check_api(lab, "POST", path, body, 202)["runId"]
                state = await_value(lambda: lab.rt.snap(rid), lambda s: s["run"]["status"] in ("succeeded", "failed", "cancelled"),
                                    timeout=38)
                assert state["run"]["status"] == "succeeded", (raw, state["run"], state.get("outputs"))
                assert state["run"]["workflowRevision"] == installed["revision"]
                assert not state["outputs"][0].get("terminal"), (raw, state["outputs"])
                def out(n):
                    return lab.rt.node(rid, n)["output"]
                plan = out("scene_policy")["result"]
                assert out("scene_policy")["system"]["rewrite"] == (rewrite or raw)
                assert out("scene_policy")["system"]["emotion"] == feeling
                assert plan["route"] == expected, (raw, data, expected, plan)
                actual = out("join")["routeDecision"]
                previous = out("scene_remember")["session"]["sceneHistory"]
                if terminal is None:
                    assert actual["kind"] == "default" and previous == old, (raw, previous)
                else:
                    receipt = out("scene_receipt")["message"]["sceneResult"]
                    assert actual["kind"] == "intent" and actual["condition"]["intent"] == expected
                    assert receipt["origin"]["workflowId"] == actual["workflow"]["workflowId"]
                    assert installed["refs"][receipt["origin"]["workflowId"]] == expected
                    assert receipt["terminals"] == [terminal], (raw, receipt)
                    assert previous[-1]["outcome"] == terminal and previous[-1]["route"] == expected
                    if old and not new and plan["continues"]:
                        assert previous[:-1] == old[-5:], (raw, previous)
                    else:
                        assert len(previous) == 1, (raw, previous)
                    assert not any(phrase in previous[-1]["detail"] for phrase in ("已接通", "投诉已处理", "实际已取消", "已扣费"))
                delta = len(orders.arrivals) - original_size
                assert delta == (1 if terminal == "test_receipt" else 0), (raw, orders.arrivals)
                if delta:
                    assert orders.arrivals[-1] == {k: old_quote[0][k] for k in ("orderId", "quoteId", "amountFen")}
                    assert "测试回执" in state["outputs"][0]["text"]
                    assert "测试回执" in previous[-1]["detail"]
                    assert check_api(lab, "POST", path, body)["runId"] == rid
                    assert len(orders.arrivals) == original_size + 1
                if scene is cancel:
                    old_quote[0] = out("scene_quote")["session"]["cancellationQuote"]
                    if terminal == "quoted":
                        order = old_quote[0]["orderId"]
                        assert old_quote[0]["amountFen"] == orders.ledger[order]
                        assert order in state["outputs"][0]["text"] and f"{orders.ledger[order] / 100:.2f} 元" in state["outputs"][0]["text"]
                    elif terminal == "clarify":
                        assert "没有提交取消" in state["outputs"][0]["text"] and old_quote[0] == {}
                    else:
                        assert old_quote[0] == {}
                log.append(dict(scene=scene.__name__,run=rid,revision=installed["revision"],edge=actual["edgeId"],
                                route=expected,exit=terminal or "default",writes=delta))
                return plan

            old_quote = [{}]
            return send

        hand = install(lab, ws, handoff, {
            handoff.FIRST: child("提供一次可选帮助", "retention_known", "可先尝试自助，也可以选择转人工。"),
            handoff.DIRECT: child("引导人工交接", "quiet_handoff", "请从本页申请人工，等待实际接通回执。")}, recorder)
        ask = conversation(handoff, hand)
        user = dict(intent=handoff.FIRST, preference="person")
        ask("我想找人工", user, handoff.FIRST, "retention_known")
        ask("我还是找个人吧", user, handoff.DIRECT, "quiet_handoff", rewrite="用户坚持联系人工")
        ask("还是要人工", user, handoff.DIRECT, "quiet_handoff")
        # 注入真实流程走完后的两种坏回执。不能追加办结记录，且下一轮仍沿用旧记录。
        rejected = []
        wpath = "/workflows/" + hand["workflow"]
        for fault in ("source_mismatch", "missing_exit", "missing_output"):
            head = check_api(lab, "GET", wpath)
            current = next(n["config"] for n in head["graph"]["nodes"] if n["id"] == "scene_record")
            valid_id = next(k for k,v in hand["refs"].items() if v == handoff.DIRECT)
            broken = {"origin": {"workflowId": uid() if fault == "source_mismatch" else valid_id, "revision": 1},
                      "terminals": [] if fault == "missing_exit" else ["quiet_handoff"],
                      "outputs": [] if fault == "missing_output" else ["不应写入的假记录"]}
            current["bindings"]["message"] = {"source": "literal", "value": {
                "routePlan": {"route": handoff.DIRECT, "continues": True, "refs": []}, "sceneResult": broken}}
            check_api(lab, "PUT", wpath, {"revision": head["revision"], "graph": head["graph"]})
            sessions = "/agents/" + hand["agent"] + "/sessions"
            sid = check_api(lab, "GET", sessions)["items"][0]["id"]
            def stored():
                return lab.sql("SELECT vars_json FROM agent_scoped_sessions WHERE scope_key=?", ("debug:"+sid,))[0][0]
            before = stored()
            rid = check_api(lab, "POST", sessions+"/"+sid+"/turns", {"id":uid(), "message":"还是要人工"}, 202)["runId"]
            state = lab.rt.wait(rid)
            assert state["outputs"][0].get("terminal") and state["outputs"][0]["degradation"]["nodeId"] == "scene_record"
            assert before == stored()
            rejected.append({"fault": fault, "run": rid, "committed": False})

        driver = install(lab, ws, dispatch, {
            dispatch.GEO: child("核对定位", "geo_align", "请核实定位权限和实际服务区。"),
            dispatch.ACCOUNT: child("核对司机审核", "status_review", "请查看账号审核状态。")}, recorder)
        ask = conversation(dispatch, driver)
        ask("司机端定位不准", dict(intent=dispatch.GEO), dispatch.GEO, "geo_align")
        ask("照上步核对仍无效，真烦", dict(intent=dispatch.WAIT, feedback="last_tried"),
            dispatch.REVIEW, "review_location", angry=True, rewrite="定位权限和服务区已查，仍无单")
        ask("刚刚出现待审核提示", dict(intent=dispatch.WAIT, newFinding="block"), dispatch.ACCOUNT, "status_review")
        district = install(lab, ws, branch, {
            branch.LOCATION: child("核对城市和地区", "district_unknown", "请问在哪个区？"),
            branch.DISTRICT: child("查新网点", "branch_resolved", "此次核对的是演示东区。")}, recorder)
        ask = conversation(branch, district)
        ask("快告诉我哪里有分公司", dict(intent=branch.LOCATION,area="incomplete"), branch.LOCATION, "district_unknown")
        ask("还是没法查，太糟了", dict(intent=branch.LOCATION,area="incomplete",update="still_blocked"),
            branch.REVIEW, "verify_area", angry=True)
        ask("改查东区", dict(intent=branch.LOCATION,area="covered",update="supplied"), branch.DISTRICT, "branch_resolved", new=True)
        fee, follow = "complaint_billing_dispute", "complaint_case_followup"
        support = install(lab, ws, complaint, {
            fee: child("核对支付证据", "verify_fields", "仅核对支付事实。"),
            follow: child("查新工单", "receipt_lookup", "按新回执核对处理阶段。")}, recorder)
        ask = conversation(complaint, support)
        ask("扣款金额有问题", dict(intent=fee,turn="ask"), fee, "verify_fields")
        ask("材料还是核对不了，真烦", dict(intent=fee,turn="retry"), "complaint_material_handoff",
            "payment_material", angry=True)
        t = ask("换个问题，请看 TS81002", dict(intent=follow,filing="reference",turn="status"), follow, "receipt_lookup", new=True)
        assert not t["continues"] and t["refs"] == ["TS81002"]

        cancel_agent = install(lab, ws, cancel, quote_graphs(lab, ws, orders), cfg.receipt_function(ws,capture_quote=True))
        preview = dict(intent="cancellation_fee_preview", phase="before", turn="ask", quote="unknown")
        act = dict(intent="passenger_cancel", phase="before", turn="act", quote="visible")
        confirm = "确认取消 A1024，费用 8 元"
        for text, facts, expected, terminal in [
            ("不要取消", dict(act, turn="withdraw"), "other", None),
            ("确认取消 B2048，费用 12 元", act, "passenger_cancel", "clarify"),
            ("确认取消 A1024 和 B2048，费用 8 元", act, "passenger_cancel", "clarify"),
            ("确认取消 A1024，费用 12 元", act, "passenger_cancel", "clarify"),
            ("还是算了", act, "passenger_cancel", "clarify"),
            (confirm, act, "passenger_cancel", "test_receipt")]:
            ask = conversation(cancel, cancel_agent)
            ask("订单 A1024 取消多少钱？", preview, "cancellation_fee_preview", "quoted")
            t = ask(text, facts, expected, terminal, rewrite=confirm)
            if text.startswith("确认取消 B"):
                assert not t["continues"] and t["refs"] == ["B2048"]
            if terminal is None or terminal == "test_receipt":
                ask(confirm, act, "passenger_cancel", "clarify")
        ask = conversation(cancel, cancel_agent)
        ask("订单 B2048 取消多少钱？", preview, "cancellation_fee_preview", "quoted")
        ask(confirm, act, "passenger_cancel", "clarify")
        assert len(orders.arrivals) == 1 and not lab.model.writes
        return dict(scenarios=5, turns=len(log), sampleWrites=len(orders.arrivals), rejectedReceipts=rejected, runEvidence=log)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--jar")
    args = parser.parse_args()
    print(json.dumps(run(args.jar),ensure_ascii=False))

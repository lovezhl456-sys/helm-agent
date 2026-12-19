"""从独立工作流入口检查实收动作、业务状态及最终回执。模型和出票服务均为回环替身。"""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from uuid import uuid4

from runtime_support import model_graph


AUTO = {"mode": "auto"}
REQUIRED = {"mode": "required"}
PAIR = dict(REQUIRED, batchSize=2)
TEXT = {"mode": "receipt", "valuePath": "/content/0/text"}
NUMBER = {"mode": "receipt", "valuePath": "/structuredContent/orders/0/ticket~1id",
          "statusPath": "/structuredContent/state~0code", "expectedStatus": "200"}
ORDER = {"order": {"id": "A23", "quantity": 1}}
FORGED = "未经核验的票号-X00"
SCHEMA = {
    "type": "object", "properties": {"order": {"$ref": "#/$defs/order"}}, "required": ["order"],
    "$defs": {"order": {
        "type": "object", "required": ["id", "quantity"],
        "properties": {
            "id": {"anyOf": [{"type": "string", "minLength": 3}, {"type": "integer", "minimum": 1}]},
            # 刻意让 5 同时命中两个分支，区分 oneOf 与 anyOf。
            "quantity": {"oneOf": [{"type": "integer", "minimum": 1}, {"const": 5}]},
        },
    }},
}


class TicketHandler(BaseHTTPRequestHandler):
    """分别记录收到的请求和实际出票。业务拒绝也可以是一次正常的协议响应。"""
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.server.methods.append("GET " + self.path)
        self.send_error(404)

    def issue(self, params):
        ledger = self.server
        ledger.calls.append(params)
        failed_before = ledger.behavior == "fail-second" and len(ledger.calls) == 2
        denied = ledger.behavior == "denied"
        number = 701 + len(ledger.tickets)
        if not (failed_before or denied):
            ledger.tickets.append((number, params["arguments"]))
        failed = failed_before or ledger.behavior == "fail-after-write"
        result = {"state~code": 403 if denied else 200, "orders": [{"ticket/id": number}],
                  "empty": "   ", "flag": True, "padded": " 200"}
        text = "出票失败" if failed else "申请已拒绝" if denied else f"票号 {number}"
        kind = "image" if ledger.behavior == "wrong-type" else "text"
        if ledger.behavior == "number-as-text":
            text = number
        if ledger.behavior == "array-as-object":
            result = [number]
        return {"content": [{"type": kind, "text": text}], "structuredContent": result, "isError": failed}

    def do_POST(self):
        rpc = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        method = rpc["method"]
        self.server.methods.append(method)
        if method == "initialize":
            if self.server.behavior == "handshake-error":
                return self.send_error(503)
            result = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}},
                      "serverInfo": {"name": "TicketFixture", "version": "1"}}
        elif method == "notifications/initialized":
            self.send_response(202)
            self.end_headers()
            return
        elif method == "tools/call":
            result = self.issue(rpc["params"])
            if self.server.behavior == "http-after-write":
                return self.send_error(503)
        else:
            return self.send_error(400)
        payload = json.dumps({"jsonrpc": "2.0", "id": rpc["id"], "result": result}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def say(text):
    return lambda _: ({"role": "assistant", "content": text}, "stop")


def issue(*args, name=None, start=0, pause=False):
    def reply(body):
        alias = name or body["tools"][0]["function"]["name"]
        calls = [{"id": f"ticket_{i}", "type": "function",
                  "function": {"name": alias, "arguments": json.dumps(arg)}}
                 for i, arg in enumerate(args or (ORDER,), start)]
        return {"role": "assistant", "content": None, "tool_calls": calls}, "tool_calls"
    reply.pause = pause
    return reply


def policy_workflows(rt, providers, model, primary, backup):
    # 主模型使用 SSE，备用使用 JSON。服务端强制区分这两条 HTTP 路径。
    for key, provider in providers.items():
        provider.update(stream_tools=key == primary[0], verify_text_tools=True)
    rt.write_config({"providers": providers})
    with HTTPServer(("127.0.0.1", 0), TicketHandler) as ledger:
        ledger.calls, ledger.tickets, ledger.methods = [], [], []
        threading.Thread(target=ledger.serve_forever, daemon=True).start()
        try:
            endpoint = f"http://127.0.0.1:{ledger.server_port}/mcp"
            # 只指向自己的服务，错误地请求外部引用也能被检测到。
            external = {"type": "object", "properties": {"order": {"$ref": endpoint + "/schema"}}}
            tools = [{"name": name, "description": name, "inputSchema": schema} for name, schema in
                     (("issue", SCHEMA), ("revoke", SCHEMA), ("external", external))]
            status, server = rt.api("POST", "/mcp/servers", {
                "name": "隔离出票", "endpoint": endpoint, "token": "test-mcp-credential", "tools": tools})
            assert status == 200, server
            return check_policies(rt, model, ledger, primary, backup, server["id"])
        finally:
            ledger.shutdown()


def check_policies(rt, model, ledger, primary, backup, server):
    counts = {"passed": 0, "blocked": 0, "invalidConfigs": 0, "mcpCalls": 0, "tickets": 0}
    before = len(model.requests)

    def request(policy, tools=("issue",), question="为 A23 出一张票", compat=False, **options):
        req = model_graph(*primary)
        req["input"] = question
        config = req["graph"]["nodes"][1]["config"]
        config.update(mcpTools=[server + "/" + name for name in tools], **options)
        if compat:
            config["toolCallMode"] = "compat"
        else:
            config.update(toolCallMode="strict", backupModelId="/".join(backup))
        if policy is not None:
            config["toolPolicy"] = policy
        return req

    def preflight(req):
        status, report = rt.api("POST", "/template-check", {"graph": req["graph"]})
        assert status == 200, report
        return next(row for row in report["nodes"] if row["id"] == "p")

    boundary = dict(NUMBER, valuePath="/structuredContent/" + "x" * 237, expectedStatus="1" * 128)
    for policy in (None, AUTO, REQUIRED, NUMBER, boundary, dict(REQUIRED, batchSize=1), dict(REQUIRED, batchSize=8)):
        req = request(policy)
        expected = None if policy in (None, AUTO) else policy
        node = preflight(req)
        assert not node.get("blocked") and node.get("toolPolicy") == (expected and expected["mode"]), node
        assert node.get("toolBatchSize") == (expected and expected.get("batchSize")), node
        assert ("toolBatchSize" in node) == ("batchSize" in (expected or {})), node
        status, saved = rt.api("POST", "/workflows", {"graph": req["graph"]}, str(uuid4()))
        assert status == 201, saved
        status, read = rt.api("GET", "/workflows/" + saved["id"])
        assert status == 200 and read["graph"]["nodes"][1]["config"].get("toolPolicy") == expected, read

    def invalid(policy, **options):
        status, result = rt.submit(request(policy, **options))
        assert status == 422 and result["error"]["code"] == "GRAPH_INVALID", (policy, options, result)
        assert result["error"]["path"].startswith("graph.nodes[1].config.toolPolicy"), result
        counts["invalidConfigs"] += 1

    for policy in ({}, {"mode": "unknown"}, dict(AUTO, valuePath=TEXT["valuePath"]),
                   dict(REQUIRED, extra=True), {"mode": "receipt"}, dict(TEXT, expectedStatus="ok"),
                   dict(TEXT, statusPath=NUMBER["statusPath"]), dict(NUMBER, statusPath="/content/0/text")):
        invalid(policy)
    for path in ("/content/01/text", "/content/-1/text", "/content/0", "/structuredContent",
                 "/structuredContent//a", "/structuredContent/a/", "/structuredContent/b~2",
                 "/structuredContent/" + "x" * 238):
        invalid(dict(TEXT, valuePath=path))
    for value in (False, "", " 200", "200 ", "1" * 129):
        invalid(dict(NUMBER, expectedStatus=value))
    invalid(REQUIRED, tools=())
    invalid(TEXT, tools=())
    invalid(TEXT, tools=("issue", "revoke"))
    invalid(TEXT, format="json")
    assert preflight(request(REQUIRED, agentRole="answer"))["toolPolicy"] == "required"
    for value in (None, True, "2", 2.0, 1.5, 0, -1, 9, 4294967297):
        invalid(dict(REQUIRED, batchSize=value))
    invalid(dict(AUTO, batchSize=1))
    invalid(dict(TEXT, batchSize=1))

    # 不访问远程 Schema，预检与普通运行都要在请求模型之前发现不支持的引用。
    req = request(REQUIRED, tools=("external",))
    node = preflight(req)
    assert node.get("blocked") and node["code"] == "MCP_SCHEMA_UNSUPPORTED", node
    rid = rt.create(req)
    assert rt.wait(rid)["run"]["status"] == "failed"
    assert rt.node(rid, "p")["node"]["error"]["code"] == "MCP_SCHEMA_UNSUPPORTED"
    assert not ledger.methods and not ledger.calls and len(model.requests) == before
    counts["blocked"] += 1

    def exercise(label, policy, *script, answer=None, error=None, calls=0, writes=None, behavior="ok", followups=None,
                 switched=False, rechecked=False, replay=False, arguments=ORDER, **options):
        assert bool(answer) != bool(error), label
        req = request(policy, **options)
        ledger.calls, ledger.tickets, ledger.methods, ledger.behavior = [], [], [], behavior
        model.mark, model.case = len(model.requests), script
        pause = getattr(script[0], "pause", False)
        if pause:
            model.paused.clear()
            model.resume.clear()
        key = str(uuid4())
        status, run = rt.submit(req, key)
        assert status == 202, (label, run)
        rid = run["runId"]
        if pause:
            try:
                assert model.paused.wait(5), label
                assert not rt.node(rid, "p").get("toolEvents") and not ledger.methods, label
            finally:
                model.resume.set()
        snap, detail = rt.wait(rid), rt.node(rid, "p")
        if replay:
            assert rt.submit(req, key)[1]["runId"] == rid, label
        sent = model.requests[model.mark:]
        trace = (label, snap["run"]["status"], detail["node"].get("error"), len(sent), ledger.calls)
        assert len(sent) == len(script), trace
        for i, (path, body) in enumerate(sent):
            provider, name = backup if switched and i else primary
            assert path == f"/{provider}/chat/completions" and body["model"] == name, trace
            assert body["stream"] is (provider == primary[0]), trace
            assert len(body["tools"]) == 1 and body["tools"][0]["function"]["name"].endswith("_issue"), trace
            assert body["tools"][0]["function"]["parameters"] == SCHEMA, trace
            assert req["input"] in body["messages"][1]["content"], trace
        expected = None if policy in (None, AUTO) else policy
        frozen = json.loads(rt.sql("SELECT model_profile_json FROM runs WHERE id=?", (rid,))[0][0])
        assert frozen["nodes"]["p"].get("toolPolicy") == expected, trace
        assert detail.get("toolPolicy") == (expected and expected["mode"]), trace
        assert detail.get("toolBatchSize") == (expected and expected.get("batchSize")), trace
        assert ("toolBatchSize" in detail) == ("batchSize" in (expected or {})), trace
        writes = calls if writes is None else writes
        assert ledger.calls == [{"name": "issue", "arguments": arguments}] * calls, trace
        assert ledger.tickets == [(701 + i, arguments) for i in range(writes)], trace
        not_sent = behavior == "handshake-error"
        methods = ["initialize"] if not_sent else ["initialize", "notifications/initialized", "tools/call"] * calls
        assert ledger.methods == methods, trace
        events = detail.get("toolEvents", [])
        if switched:
            change, *events = events
            assert change["kind"] == "model.continued" and change["data"]["reason"] == "guardFallback", trace
            assert sent[1][1]["messages"] == sent[0][1]["messages"], trace
        if rechecked:
            check, *events = events
            assert check["kind"] == "model.continued" and check["data"]["reason"] == "toolRecheck", trace
            assert sent[1][1]["messages"][1:] == sent[0][1]["messages"][1:], trace
        # 每次续问携带此前所有回执。切换或复核的请求没有工具回执。
        continued = sent[1 + int(switched or rechecked):]
        if followups is None:
            followups = (calls,) if continued else ()
        assert len(continued) == len(followups), trace
        for i in range(calls + int(not_sent)):
            start, finish, *events = events
            failed = error == "MCP_HTTP" or error == "MCP_TOOL_ERROR" and i == calls - 1
            assert start["kind"] == "mcp.started" and finish["kind"] == ("mcp.failed" if failed else "mcp.succeeded"), trace
            assert start["data"]["callId"] == finish["data"]["callId"] == f"ticket_{i}", trace
            assert start["data"]["arguments"] == arguments, trace
            if error == "MCP_HTTP":
                err = finish["data"]["error"]
                assert err["code"] == "MCP_HTTP" and err.get("beforeTool", False) is not_sent, trace
                assert "result" not in finish["data"], trace
                continue
            assert finish["data"]["result"]["isError"] is failed, trace
            if i + 1 in followups:
                event, *events = events
                assert event["kind"] == "model.continued", trace
        assert not events, trace
        for (_, body), count in zip(continued, followups):
            results = [m for m in body["messages"] if m["role"] == "tool"]
            assert [(m["tool_call_id"], json.loads(m["content"])["content"][0]["text"]) for m in results] == [
                (f"ticket_{i}", f"票号 {701 + i}") for i in range(count)], trace
        assert FORGED not in json.dumps([snap, detail, sent], ensure_ascii=False), trace
        if error:
            assert snap["run"]["status"] == "failed" and detail["node"]["error"]["code"] == error, trace
            assert not snap["outputs"] and not detail.get("output") and not detail["modelCall"].get("responseText"), trace
            counts["blocked"] += 1
        else:
            assert snap["run"]["status"] == "succeeded" and detail["modelCall"]["status"] == "succeeded", trace
            assert snap["outputs"][0]["text"].strip() == detail["output"]["text"].strip() == answer, trace
            assert detail["modelCall"]["responseText"].strip() == answer, trace
            counts["passed"] += 1
        counts["mcpCalls"] += calls
        counts["tickets"] += writes

    # 缺信息可澄清。一个已经登记、但本节点未选择的操作不可借此被派发。
    reply = {"mode": "reply", "text": "不能代替业务成功的固定答复"}
    clarify = "请提供订单号。"
    exercise("缺参数", AUTO, say(clarify), question="帮我出票", answer=clarify)
    exercise("补全后允许概述", REQUIRED, issue(), say("已完成出票。"), question="订单号 A23，请出一张票。",
             answer="已完成出票。", calls=1)
    exercise("工具不适用", None, say("四"), question="二加二是多少？", answer="四")
    exercise("缺少撤销工具", AUTO, issue(name="m1_revoke"), question="撤销订单 A23", error="MCP_NOT_SELECTED")
    exercise("缺少订单号", REQUIRED, issue({"order": {"quantity": 1}}), error="MCP_ARGUMENTS", onError=reply)
    wrong = {"order": {"id": "A", "quantity": 1}}
    exercise("整批校验 anyOf", REQUIRED, issue(ORDER, wrong), error="MCP_ARGUMENTS")
    exercise("oneOf 有两个匹配项", TEXT, issue({"order": {"id": "A23", "quantity": 5}}), error="MCP_ARGUMENTS")
    exercise("自动模式保留旧校验", AUTO, issue(wrong), "normal", answer="票号 701", calls=1, arguments=wrong)
    exercise("同名同参两个编号", REQUIRED, issue(ORDER, ORDER), "normal", answer="票号 701 / 票号 702", calls=2)
    exercise("第二笔失败", REQUIRED, issue(ORDER, ORDER), error="MCP_TOOL_ERROR", calls=2, writes=1,
             behavior="fail-second", replay=True, onError=reply)
    exercise("先出票后返回错误", TEXT, issue(), error="MCP_TOOL_ERROR", calls=1, writes=1,
             behavior="fail-after-write", replay=True)
    # 同为 HTTP 503。握手失败时没有发出业务请求，写入后的 HTTP 错误则不能推定未执行。
    exercise("握手即失败", TEXT, issue(), error="MCP_HTTP", behavior="handshake-error", replay=True)
    exercise("出票后网关失败", TEXT, issue(), error="MCP_HTTP", behavior="http-after-write",
             calls=1, writes=1, replay=True)

    # 兼容复核也要先校验候选，不能让额外的模型请求越过参数或单次派发限制。
    def suggest(value):
        return say("<tool_call>" + json.dumps(value) + "</tool_call>")

    candidate = {"name": "m1_issue", "arguments": ORDER}
    exercise("复核后核对回执", TEXT, suggest(candidate), issue(), "normal", answer="票号 701", calls=1,
             compat=True, rechecked=True)
    exercise("复核前验证参数", REQUIRED, suggest(dict(candidate, arguments=wrong)), error="MCP_ARGUMENTS", compat=True)
    ambiguous = ('<｜DSML｜tool_calls><｜DSML｜invoke name="m1_issue"><｜DSML｜parameter name="order" string="true">'
                 'A23<｜DSML｜parameter name="quantity" string="true">1</｜DSML｜parameter>'
                 '</｜DSML｜invoke></｜DSML｜tool_calls>')
    exercise("复核前拦截歧义参数", REQUIRED, say(ambiguous), error="MODEL_TOOL_PROTOCOL", compat=True)
    repeat = issue()
    repeat.repeat_index = True
    exercise("同一增量重复调用序号", REQUIRED, repeat, error="MODEL_TOOL_PROTOCOL")

    # 分段推理不应成为最终答复，分散在多个 text 部件中的正文协议仍应阻断。
    typed = say([{"type": "text", "text": "票号 "}, {"type": "think", "think": FORGED},
                 {"type": "text", "text": "701"}])
    exercise("旧节点保持字符串约束", AUTO, typed, error="MODEL_TOOL_PROTOCOL", compat=True)
    exercise("分段回执", TEXT, issue(), typed, answer="票号 701", calls=1, compat=True)
    mixed = say([{"type": "text", "text": "<|tool_"}, {"type": "think", "think": FORGED},
                 {"type": "text", "text": "calls_section_begin|>"}])
    exercise("分段标记先阻断再切换", TEXT, mixed, issue(), typed, switched=True, answer="票号 701", calls=1)
    exercise("复核前拦截多笔", TEXT, suggest([candidate, candidate]), error="MCP_CALL_LIMIT", compat=True)

    # 必须同时满足工具执行要求与模型正文策略。切换前后都不能将裸答当作执行凭证。
    exercise("裸答", REQUIRED, say(FORGED), error="MCP_CALL_REQUIRED", onError=reply)
    exercise("备用裸答", TEXT, "glm", say(FORGED), switched=True, error="MCP_CALL_REQUIRED")
    exercise("备用回执", TEXT, "glm", issue(), "normal", switched=True, answer="票号 701", calls=1)
    exercise("流式完成才执行", TEXT, issue(pause=True), "normal", answer="票号 701", calls=1)
    exercise("已出票后正文阻断", TEXT, issue(), "glm", error="MODEL_TOOL_BLOCKED", calls=1)
    exercise("禁止同批多笔", TEXT, issue(ORDER, ORDER), error="MCP_CALL_LIMIT")
    exercise("禁止续问再发", TEXT, issue(), issue(start=1), error="MCP_CALL_LIMIT", calls=1)

    # 协议成功、实际出票、回执一致需要分别检查，不能以最终文字或 HTTP 状态单独判定。
    exercise("数值及转义路径", NUMBER, issue(), say(" \n701\t "), answer="701", calls=1)
    exercise("业务拒绝", NUMBER, issue(), error="MCP_RECEIPT_INVALID", calls=1, writes=0, behavior="denied")
    exercise("缺少状态", dict(NUMBER, statusPath="/structuredContent/absent"), issue(),
             error="MCP_RECEIPT_INVALID", calls=1)
    exercise("状态必须精确匹配", dict(NUMBER, statusPath="/structuredContent/padded"), issue(),
             error="MCP_RECEIPT_INVALID", calls=1)
    exercise("非文本内容伪装成文本", TEXT, issue(), error="MCP_RECEIPT_INVALID", calls=1, behavior="wrong-type")
    exercise("文本回执类型错误", TEXT, issue(), error="MCP_RECEIPT_INVALID", calls=1, behavior="number-as-text")
    exercise("结构化回执顶层类型错误", dict(TEXT, valuePath="/structuredContent/0"), issue(),
             error="MCP_RECEIPT_INVALID", calls=1, behavior="array-as-object")
    for path in ("/content/1/text", "/structuredContent/empty", "/structuredContent/flag", "/structuredContent/orders"):
        exercise("不可作回执 " + path, dict(TEXT, valuePath=path), issue(), error="MCP_RECEIPT_INVALID", calls=1)
    exercise("回执含额外承诺", TEXT, issue(), say("票号 701，" + FORGED), error="MCP_RECEIPT_MISMATCH",
             calls=1, replay=True, onError=reply)
    exercise("备用回执不符", NUMBER, "glm", issue(), say(FORGED), error="MCP_RECEIPT_MISMATCH",
             calls=1, switched=True)

    # 批次数量是显式的业务要求。未设置时，旧的 required 仍可多轮调用。
    exercise("缺省可分两批", REQUIRED, issue(), issue(start=1), "normal",
             answer="票号 701 / 票号 702", calls=2, followups=(1, 2))
    exercise("最小单批可概述", dict(REQUIRED, batchSize=1), issue(), say("已出票。"), answer="已出票。", calls=1)
    exercise("最大单批", dict(REQUIRED, batchSize=8), issue(*([ORDER] * 8)), "normal", calls=8,
             answer=" / ".join(f"票号 {701 + i}" for i in range(8)))
    exercise("备用完成指定批次", PAIR, "glm", issue(ORDER, ORDER), "normal", switched=True,
             answer="票号 701 / 票号 702", calls=2)
    exercise("不调用仍报缺少调用", PAIR, say(FORGED), error="MCP_CALL_REQUIRED")
    exercise("单批少一笔", PAIR, issue(), error="MCP_CALL_LIMIT", onError=reply)
    exercise("单批多一笔", PAIR, issue(ORDER, ORDER, ORDER), error="MCP_CALL_LIMIT")
    exercise("兼容复核前校验数量", PAIR, suggest(candidate), error="MCP_CALL_LIMIT", compat=True)
    exercise("备用少一笔", PAIR, "glm", issue(), switched=True, error="MCP_CALL_LIMIT")
    exercise("禁止第二批", PAIR, issue(ORDER, ORDER), issue(ORDER, ORDER, start=2),
             error="MCP_CALL_LIMIT", calls=2, replay=True)
    counts["modelRequests"] = len(model.requests) - before
    return counts

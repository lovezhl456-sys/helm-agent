"""真实 Helm 受理、重启和清理，配合隔离模型与回环出票工具检查跨运行防重。"""

from tests.support.runtime_support import ROOT, Runtime, await_value, model_graph
from tests.support.models.operation import ACTION, QUERY, READ, SECRET, encode, ticket_server
from tests.support.models.store import documents, expire


def check(rt, fixture):
    raw = {"name": "出票查证", "endpoint": f"http://127.0.0.1:{fixture.server_port}/mcp", "tools": [
        {"name": "issue", "inputSchema": ACTION}, {"name": "another", "inputSchema": ACTION},
        {"name": "lookup", "inputSchema": QUERY, "annotations": READ},
        {"name": "wrongType", "inputSchema": dict(QUERY, properties={"key": {"type": "integer"}}), "annotations": READ},
        {"name": "fake", "inputSchema": QUERY, "annotations": {"readOnlyHint": "true"}},
        {"name": "unsafe", "inputSchema": QUERY, "annotations": dict(READ, destructiveHint=True)}]}
    status, server = rt.api("POST", "/mcp/servers", raw)
    assert status == 200, server
    prefix = server["id"] + "/"
    assert [t["name"] for t in server["tools"] if t.get("annotations") == READ] == ["lookup", "wrongType"]

    def request(value, tool="issue", probe="lookup", mode="strict", success="issued", guarded=True, receipt=False):
        req = model_graph("deepseek", "deepseek-flash")
        graph = req["graph"]
        cfg = graph["nodes"][1]["config"]
        cfg.update(mcpTools=[prefix + tool], toolCallMode=mode)
        req["input"] = str(value)
        if not guarded:
            return req
        operation = {"keyPath": "/requestId"}
        if probe:
            cfg["mcpTools"].insert(0, prefix + probe)
            operation["status"] = {"tool": prefix + probe, "argument": "key", "keyPath": "/structuredContent/key",
                                   "statePath": "/structuredContent/state", "success": success}
        rule = cfg["toolPolicy"] = {"mode": "required", "operation": operation}
        if receipt:
            rule.update(mode="receipt", valuePath="/content/0/text")
        if isinstance(value, list):
            kind = "string" if isinstance(value[0], str) else "integer"
            schema = {"type": "object", "properties": {"ids": {"type": "array", "items": {"type": kind}}},
                      "required": ["ids"], "additionalProperties": False}
            upstream = model_graph("deepseek", "deepseek-flash", format="structured")["graph"]["nodes"][1]
            upstream.update(id="approved", name="测试来源")
            upstream["config"]["outputSchema"] = schema
            graph["nodes"].insert(1, upstream)
            graph["edges"][0]["to"] = "approved"
            graph["edges"].append({"id": "toIssue", "from": "approved", "port": "next", "to": "p"})
            rule["objects"] = {"path": "/requestId", "source": "structured.ids"}
        else:
            rule["match"] = {"/requestId": "question"}
        return req

    def submit(value, behavior="ok", quantity=1, reverse=False, **options):
        args = [dict(requestId=x, quantity=quantity) for x in (value if isinstance(value, list) else [value])]
        if reverse:
            args = [dict(reversed(list(arg.items()))) for arg in args]

        fixture.arguments, fixture.behavior = args, behavior
        return rt.create(request(value, **options))

    def finish(rid, error=None, state=None, checked=False, position=None):
        snap, detail = rt.wait(rid), rt.node(rid, "p")
        trace = (rid, snap["run"]["status"], detail["node"].get("error"))
        assert SECRET not in encode([snap, detail])
        if error:
            assert snap["run"]["status"] == "failed" and not snap["outputs"], trace
            assert detail["node"]["error"]["code"] == error, trace
        else:
            assert snap["run"]["status"] == "succeeded" and snap["outputs"][0]["text"] == "T123", trace
        if state:
            events = detail.get("toolEvents", [])
            assert events[-1]["kind"] == "mcp.operation"
            expected = {"state": state, "checked": checked}
            if position:
                expected.update(position=position[0], batchSize=position[1])
            assert events[-1]["data"] == expected
            assert all(e["kind"] != "mcp.started" for e in events)

    def expect(value, error=None, writes=0, checks=0, state=None, position=None, **options):
        start, before = len(fixture.writes), len(fixture.queries)
        rid = submit(value, **options)
        finish(rid, error, state, checks > 0, position)
        assert len(fixture.writes) - start == writes, (value, error, fixture.writes[start:])
        assert fixture.queries[before:] == ([{"key": value}] if checks else []), fixture.queries[before:]
        return rid

    for probe in ("fake", "unsafe"):
        code, report = rt.api("POST", "/template-check", {"graph": request("bad", probe=probe)["graph"]})
        assert code == 200 and any(n.get("code") == "MCP_OPERATION_STATUS" for n in report["nodes"]), report
        expect("bad", "MCP_OPERATION_STATUS", probe=probe)
    assert not fixture.requests
    expect("bad", "MCP_OPERATION_STATUS", probe="wrongType")
    expect("A" * 257, "MCP_OPERATION_KEY")
    expect("hidden", "MCP_NOT_SELECTED", behavior="ask-lookup")
    for mode in ("strict", "compat"):
        expect("legacy", guarded=False, mode=mode, writes=1)
    original = expect("private-request-01", writes=1)
    expect("private-request-01", "MCP_OPERATION_CONFIRMED", reverse=True, mode="compat", state="confirmed")
    expect("private-request-01", "MCP_OPERATION_CONFLICT", quantity=2, state="conflict")
    expect("private-request-01", writes=1, tool="another")
    expect("amount", writes=1, behavior="precise-1")
    expect("amount", "MCP_OPERATION_CONFLICT", behavior="precise-2", state="conflict")
    # 最终模型答复失败并不能撤销已成功的业务操作。
    expect("claimed", "MCP_RECEIPT_MISMATCH", writes=1, behavior="wrong-reply", receipt=True)
    expect("claimed", "MCP_OPERATION_CONFIRMED", state="confirmed", receipt=True)
    expect("verified-receipt", writes=1, receipt=True, mode="compat")
    expect("temporary", "MCP_HTTP", behavior="handshake-error")
    expect("temporary", writes=1)

    expect("unknown", "MCP_HTTP", behavior="after-write", writes=1)
    expect("unknown", "MCP_OPERATION_UNKNOWN", success="different", state="unknown")
    expect("unknown", "MCP_OPERATION_CONFLICT", quantity=3, state="conflict")
    for behavior in ("wrong-key", "waiting", "tool-error", "lookup-error", "duplicate-json", "duplicate-sse", "overflow-id"):
        expect("unknown", "MCP_OPERATION_UNKNOWN", behavior=behavior, checks=1, state="unknown")
    expect("unknown", "MCP_OPERATION_CONFIRMED", checks=1, state="verified")
    expect("unknown", "MCP_OPERATION_CONFIRMED", state="verified")
    expect("unknown", "MCP_OPERATION_UNKNOWN", success="cancelled", state="unknown")
    expect("no-query", "MCP_PROTOCOL", probe=None, behavior="duplicate-json", writes=1)
    expect("no-query", "MCP_OPERATION_UNKNOWN", state="unknown")

    # 整批先占用；遇到已存在的末笔，不派发也不占住之前的新业务键。
    expect(["fresh", "temporary"], "MCP_OPERATION_CONFIRMED", state="confirmed", position=(2, 2))
    expect(["fresh", "fail-after", "unstarted"], "MCP_HTTP", writes=2)
    assert [args["requestId"] for _, args in fixture.writes[-2:]] == ["fresh", "fail-after"]
    expect("fresh", "MCP_OPERATION_CONFIRMED")
    expect("fail-after", "MCP_OPERATION_CONFIRMED", checks=1, state="verified")
    expect("unstarted", writes=1)
    expect([9007199254740992, 9007199254740993], writes=2)
    expect("9007199254740993", "MCP_OPERATION_CONFLICT")

    def pause(value, behavior):
        fixture.paused.clear()
        fixture.resume.clear()
        first = submit(value, behavior)
        assert fixture.paused.wait(8), value
        expect(value, "MCP_OPERATION_PENDING", state="pending")
        return first

    # 先在握手处中断，未派发的占用在重启后可用。顺带让原运行过期，防重记录不得过期。
    pause("held", "pause-handshake")
    rt.end(crash=True)
    fixture.resume.set()
    expire(rt, original)
    rt.start()
    assert rt.api("GET", "/runs/" + original)[0] == 404
    expect("private-request-01", "MCP_OPERATION_CONFIRMED")
    expect("held", writes=1)

    # 工具实收后进程中断。重启后已派发记录只能查证；查证本身在途也阻止并发请求。
    pause("crash", "pause-call")
    assert fixture.writes[-1][1]["requestId"] == "crash"
    rt.end(crash=True)
    fixture.resume.set()
    rt.start()
    first = pause("crash", "pause-call")
    fixture.resume.set()
    finish(first, "MCP_OPERATION_CONFIRMED", "verified", True)
    assert sum(args["requestId"] == "crash" for _, args in fixture.writes) == 1
    assert fixture.queries.count({"key": "crash"}) == 1

    # 已送达时取消不释放业务键，后续请求仍须查证。
    first = pause("cancelled", "pause-call")
    assert rt.api("POST", f"/runs/{first}/cancel", {})[0] == 200
    fixture.resume.set()
    assert rt.wait(first)["run"]["status"] == "cancelled"
    await_value(lambda: [row["status"] for row in documents(rt) if "owner" in row], lambda states: not states)
    expect("cancelled", "MCP_OPERATION_CONFIRMED", checks=1, state="verified")

    # 改变服务修订不能绕过防重，也不能用新修订查询旧运行。
    expect("pinned", "MCP_HTTP", behavior="after-write", writes=1)
    assert rt.api("PUT", "/mcp/servers/" + server["id"], dict(raw, revision=server["revision"]))[0] == 200
    expect("pinned", "MCP_OPERATION_UNKNOWN", state="unknown")
    expect("private-request-01", "MCP_OPERATION_CONFIRMED")
    docs = documents(rt)
    assert docs and all("owner" not in row for row in docs)
    assert all(value not in encode(docs) for value in ("private-request-01", "T123", SECRET, "9007199254740993"))
    assert SECRET not in encode(fixture.requests)
    for body in fixture.requests:
        if "tools" in body:
            assert len(body["tools"]) == 1
            assert body["tools"][0]["function"]["name"].endswith(("_issue", "_another"))
    print(f"跨运行防重、整批占用、原运行过期、两处崩溃重启及只读查证通过。"
          f"模型 {len(fixture.requests)} 次，出票替身实收 {len(fixture.writes)} 笔，查证 {len(fixture.queries)} 次。")


def run():
    with ticket_server() as fixture:
        rt = Runtime(ROOT / "deploy/java-test-service.sh", fixture)
        try:
            rt.start()
            check(rt, fixture)
        finally:
            fixture.resume.set()
            rt.close()


if __name__ == "__main__":
    run()

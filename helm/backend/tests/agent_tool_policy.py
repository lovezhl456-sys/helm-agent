"""从 Agent 会话入口验证子流程和公共模板的模型策略。只接入回环替身。"""
import json
import threading
from http.server import ThreadingHTTPServer

from agent_workspace import uid
from authoring_fixture import AuthoringFixture
from runtime_support import FIXTURE_KEY, ROOT, Runtime, model_graph
from tool_call_compat import DECOY, DEEPSEEK, QWEN, VALUES, ModelHandler
from tool_policy_cases import FORGED, TEXT, say


def run():
    model = ThreadingHTTPServer(("127.0.0.1", 0), ModelHandler)
    model.url = f"http://127.0.0.1:{model.server_port}"
    model.requests = []
    threading.Thread(target=model.serve_forever, daemon=True).start()
    mcp = AuthoringFixture()
    rt = Runtime(ROOT / "deploy/java-test-service.sh", model)
    try:
        providers = {p: {"base_url": f"{model.url}/{p}", "api_key": FIXTURE_KEY + "-" + p,
                         "models": [name], "stream_tools": p == QWEN[0], "verify_text_tools": True}
                     for p, name in (QWEN, DEEPSEEK)}
        rt.write_config({"providers": providers, "default_model": "/".join(QWEN)})
        rt.start()
        check(rt, model, mcp)
    finally:
        rt.close()
        mcp.close()
        model.shutdown()
        model.server_close()


def check(rt, model, mcp):
    def api(method, path, body=None, status=200, key=None):
        code, data = rt.api(method, path, body, key)
        assert code == status, (path, code, data)
        return data

    strict = {"toolCallMode": "strict", "backupModelId": "/".join(DEEPSEEK)}
    guarded = dict(strict, toolPolicy=TEXT)
    single = {"toolCallMode": "compat", "toolPolicy": {"mode": "required", "batchSize": 1}}
    receipt = "工具已收到 " + VALUES[0]
    lookup = say('{"intent":"lookup"}')
    other = say('{"intent":"other"}')

    def turn(owner, node, *script, error=None, calls=0, switched=False):
        path = "/agents/" + owner["id"] + "/sessions"
        session = path + "/" + api("POST", path, {"id": uid()}, 201)["id"]
        request = {"id": uid(), "message": "请查询订单"}
        model.case, model.mark = script, len(model.requests)
        mark = len(mcp.calls)
        rid = api("POST", session + "/turns", request, 202)["runId"]
        snap = rt.wait(rid)
        detail = rt.node(rid, node)
        assert api("POST", session + "/turns", request)["runId"] == rid
        saved = api("GET", session)["turns"]
        sent = model.requests[model.mark:]
        trace = (node, snap["run"]["status"], detail["node"].get("error"), len(sent), len(mcp.calls) - mark)
        assert len(sent) == len(script) and len(saved) == 1, trace
        assert snap["run"]["workflowRevision"] == owner["workflowRevision"], trace
        assert mcp.calls[mark:] == [{"name": "echo", "arguments": {"text": VALUES[0]}}] * calls, trace
        events = detail.get("toolEvents", [])
        transitions = [e["data"] for e in events if e["data"].get("reason") == "guardFallback"]
        assert len(transitions) == int(switched), trace
        if switched:
            assert transitions[0]["from"] == "/".join(QWEN) and transitions[0]["to"] == "/".join(DEEPSEEK)
        assert sum(e["kind"] == "mcp.succeeded" for e in events) == calls, trace
        for marker in (DECOY, FORGED):
            assert marker not in json.dumps([sent, snap, detail, saved], ensure_ascii=False), trace
        if error:
            assert saved[0]["status"] == snap["run"]["status"] == "failed", trace
            assert detail["node"]["error"]["code"] == error, trace
            assert not detail["modelCall"]["responseText"] and not saved[0]["outputs"] and not snap["outputs"]
        else:
            assert saved[0]["status"] == snap["run"]["status"] == "succeeded", trace
            assert saved[0]["outputs"][0]["text"] == snap["outputs"][0]["text"] == (receipt if calls else "旧答复")
        return rid, detail, [body for _, body in sent]

    server = api("POST", "/mcp/servers", {"name": "回环订单服务", "endpoint": mcp.url + "/mcp",
                                         "token": "test-mcp-credential", "tools": [mcp.echo]})
    tool = server["id"] + "/echo"
    graph = model_graph(*QWEN)["graph"]
    config = graph["nodes"][1]["config"]
    config["mcpTools"] = [tool]
    source = api("POST", "/workflows", {"graph": graph}, 201, uid())
    flow = {"workflowId": source["id"], "intent": "lookup", "description": "查订单", "priority": 10}
    definition = {"name": "订单助手", "persona": "转述查询结果", "flows": [flow]}

    def child(agent, expected, revision):
        canvas = api("GET", "/workflows/" + agent["workflowId"])["graph"]
        node = next(n for n in canvas["nodes"] if n["config"].get("origin", {}).get("nodeId") == "p")
        cfg = node["config"]
        assert cfg["origin"]["workflowId"] == source["id"] and cfg["origin"]["revision"] == revision
        assert {k: cfg[k] for k in guarded if k in cfg} == expected, cfg
        return node["id"]

    def adopt(agent, revision):
        path = "/agents/" + agent["id"]
        request = {"revision": agent["revision"], "config": agent["config"],
                   "adoptSources": {source["id"]: revision}}
        preview = api("POST", path + "/preview", request)
        return api("PUT", path, dict(request, previewKey=preview["previewKey"]))

    # 已绑定版本保持冻结。采用新版后历史运行仍读回原策略。
    owner = api("POST", "/agents", {"id": uid(), "config": definition}, 201)
    config.update(guarded)
    api("PUT", "/workflows/" + source["id"], {"revision": 1, "graph": graph})
    original = child(owner, {}, 1)
    prior, _, _ = turn(owner, original, lookup, say("旧答复"), say("旧答复"))
    old = rt.snap(prior)
    created = api("POST", "/agents", {"id": uid(), "config": definition}, 201)
    child(created, guarded, 2)
    owner = adopt(owner, 2)
    key = child(owner, guarded, 2)
    assert rt.snap(prior) == old and not rt.node(prior, original).get("toolPolicy")

    # 记录主备请求与真实工具回填。子图失败时，不能再调用独立的 Agent 答复节点编造结果。
    _, detail, sent = turn(owner, key, lookup, "kimi", "normal", "normal", say(receipt), calls=1, switched=True)
    assert [r["model"] for r in sent] == [QWEN[1], QWEN[1], DEEPSEEK[1], DEEPSEEK[1], QWEN[1]]
    assert sent[1]["messages"] == sent[2]["messages"] and detail["toolPolicy"] == "receipt"
    assert receipt in sent[-1]["messages"][-1]["content"] and not sent[-1].get("tools")
    turn(owner, key, lookup, say(FORGED), error="MCP_CALL_REQUIRED")
    turn(owner, key, lookup, "normal", say(FORGED), calls=1, error="MCP_RECEIPT_MISMATCH")
    turn(owner, key, lookup, "glm", "minimax", switched=True, error="MODEL_TOOL_BLOCKED")
    turn(owner, key, lookup, "normal", "kimi", calls=1, error="MODEL_TOOL_BLOCKED")

    config.pop("backupModelId")
    config.update(single)
    api("PUT", "/workflows/" + source["id"], {"revision": 2, "graph": graph})
    owner = adopt(owner, 3)
    key = child(owner, single, 3)
    turn(owner, key, lookup, "parallel", error="MCP_CALL_LIMIT")
    _, detail, _ = turn(owner, key, lookup, "candidate", "normal", "normal", say(receipt), calls=1)
    assert detail["toolBatchSize"] == 1 and detail["toolEvents"][0]["data"]["reason"] == "toolRecheck"

    # 模板上的意图与答复各自使用自身的策略。模板更新在同步后才影响 Agent。
    standalone = {"name": "答复助手", "persona": "只回答工具返回值", "tools": [tool]}
    agent = api("POST", "/agents", {"id": uid(), "config": standalone}, 201)
    template = api("POST", "/agents/template", {})
    for n in template["graph"]["nodes"]:
        if n["id"] == "intent":
            n["config"].update(strict)
        elif n["id"] == "answer":
            n["config"].update(guarded, mcpTools=[tool])
    api("PUT", "/workflows/" + template["id"], {"revision": template["revision"], "graph": template["graph"]})
    turn(agent, "answer", other, say("旧答复"))
    agent = api("POST", "/agents/" + agent["id"] + "/sync",
                {"revision": agent["revision"], "config": agent["config"]})
    rid, detail, sent = turn(agent, "answer", "glm", other, "minimax", "normal", "normal",
                             calls=1, switched=True)
    assert [r["model"] for r in sent] == [QWEN[1], DEEPSEEK[1], QWEN[1], DEEPSEEK[1], DEEPSEEK[1]]
    assert not sent[0].get("tools") and not sent[1].get("tools")
    assert rt.node(rid, "intent")["toolEvents"][0]["data"]["reason"] == "guardFallback"
    assert detail["toolPolicy"] == "receipt"
    turn(agent, "answer", other, "normal", say(FORGED), calls=1, error="MCP_RECEIPT_MISMATCH")
    print("Agent 工具策略通过，子流程版本与模板同步、严格切换、兼容复核、批次与回执，"
          f"共 {len(model.requests)} 次本机模型请求、{len(mcp.calls)} 次工具实收。")


if __name__ == "__main__":
    run()

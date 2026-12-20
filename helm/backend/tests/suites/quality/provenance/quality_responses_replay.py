"""隔离回放验证。完整复用同一轮 Responses、同一工具两次调用和后续模型请求。"""
import json

from tests.support.authoring_fixture import AuthoringFixture
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.repairs import until
from tests.support.quality.admission import qualified


def bind(lab, tool):
    def api(method, path, body=None):
        status, detail = lab.rt.api(method, path, body, uid())
        assert 200 <= status < 300, (method, path, status, detail)
        return detail

    server = api("POST", "/mcp/servers", {"name": "回放工具", "endpoint": tool.url + "/mcp",
                 "token": "test-mcp-credential", "tools": [tool.echo]})
    lab.agent = lab.new_agent({"tools": [server["id"] + "/echo"]})
    agent = api("GET", "/agents/" + lab.agent)
    path = "/workflows/" + agent["workflowId"]
    wf = api("GET", path)
    answer = next(n for n in wf["graph"]["nodes"] if n["id"] == "answer")
    answer["config"].update(modelId="openai/gpt-6.2-sol", reasoningEffort="high", fastMode=True)
    api("PUT", path, {"graph": wf["graph"], "revision": wf["revision"]})
    lab.release = lab.register(lab.agent)
    lab.model.tool = 2
    lab.model.response_tool_text = ["凭证甲", "凭证乙"]
    lab.model.answers["模拟工具"] = {"content": [{"type": "text", "text": "模拟回执"}], "isError": False}


def continuation(req):
    assert "messages" not in req and req["reasoning"]["effort"] == "high"
    assert req["service_tier"] == "priority" and req["tools"][0]["name"]
    items = req["input"]
    calls = [x for x in items if x.get("type") == "function_call"]
    outputs = [x for x in items if x.get("type") == "function_call_output"]
    assert len(calls) == len(outputs) == 2
    assert [x["call_id"] for x in calls] == [x["call_id"] for x in outputs]
    assert any(x.get("type") == "reasoning" and x.get("encrypted_content") for x in items)
    return [json.loads(x["output"])["content"][0]["text"] for x in outputs]


def safe_to_display(detail):
    body = json.dumps(detail, ensure_ascii=False)
    assert "fixture-only-reasoning-" not in body
    assert "test-mcp-credential" not in body


def run():
    tool = AuthoringFixture()
    try:
        with Lab(seed=False) as lab:
            bind(lab, tool)
            turn = lab.turn("核实两张凭证")
            detail = lab.wait(turn["runId"])
            assert detail["request"]["status"] == "succeeded", detail["request"]
            safe_to_display(detail)
            posts = lab.model.response_posts
            assert len(posts) == 2 and len(tool.calls) == 2
            expected = ["工具已收到 凭证甲", "工具已收到 凭证乙"]
            assert continuation(posts[-1]) == expected
            original = [c for c in detail["calls"] if c["nodeId"] == "answer"]
            assert [c["type"] for c in original] == ["llm", "mcp", "mcp", "llm"]
            assert [c["round"] for c in original] == [1, 1, 1, 2]
            candidate = qualified(lab)

            def replay(force=False):
                n = len(posts)
                request = {"candidateId": candidate["candidateId"], "baselineReleaseId": lab.release,
                           "targetStandardVersion": candidate["standardVersion"], "cases": [{"runId": turn["runId"]}],
                           "selectedNodes": [{"nodePath": ["answer"]}] if force else []}
                batch = lab.call("POST", f"/agents/{lab.agent}/replays", request)
                root = "/replays/" + batch["batchId"]
                completed = until(lab, root, {"completed"})
                case = lab.call("GET", root + "/cases/" + completed["cases"][0]["caseId"])
                safe_to_display(case)
                assert len(tool.calls) == 2, "回放不应向原 MCP 再次派发"
                decisions = {}
                for side in ("baseline", "candidate"):
                    assert not case[side].get("error"), case[side].get("error")
                    assert case[side]["outputs"][0]["text"] == lab.model.reply
                    decisions[side] = [d for d in case[side]["decisions"] if d["nodeId"] == "answer"]
                    calls = decisions[side]
                    assert len(calls) == 4
                    # 第 1 轮两次调用同一工具。即使强制重跑，历史对照也必须逐次对应。
                    assert [call["occurrence"] for call in calls] == [0, 0, 1, 0]
                    assert [call["historicalCallId"] for call in calls] == [call["callId"] for call in original]
                    assert not any("toolEvidence" in call for call in calls if call["resultSource"] == "history")
                assert len(posts) - n == (4 if force else 2)
                if not force:
                    assert [d["inputMd5"] for d in decisions["baseline"]] == [c["inputMd5"] for c in original]
                    assert all(d["resultSource"] == "history" for d in decisions["baseline"])
                return decisions

            same = replay()["candidate"]
            assert [d["reason"] for d in same] == ["changed", "matched", "matched", "changed"]
            assert continuation(posts[-1]) == expected
            lab.model.response_tool_text = ["凭证甲", "凭证丙"]
            changed = replay()["candidate"]
            assert [d["resultSource"] for d in changed] == ["executed", "history", "simulated", "executed"]
            assert continuation(posts[-1]) == [expected[0], "模拟回执"]
            for calls in replay(force=True).values():
                assert all(d["reason"] == "selected" for d in calls)
                assert [d["resultSource"] for d in calls] == ["executed", "simulated", "simulated", "executed"]
            assert continuation(posts[-1]) == ["模拟回执", "模拟回执"]
            for req in lab.model.posts:
                if "messages" in req:
                    safe_to_display(req)
            print("Responses 回放通过，高推理和 Fast 生效，同参整轮复用，改参仅模拟命中的工具，强选全轮重跑。")
            return {"onlineMcpCalls": len(tool.calls), "replayMcpCalls": 0, "replays": 3}
    finally:
        tool.close()


if __name__ == "__main__":
    run()

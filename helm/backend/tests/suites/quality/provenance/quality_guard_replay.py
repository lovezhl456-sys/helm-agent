"""从已发布的 Agent 请求回放，基线和候选都须遵守各自冻结的工具策略。"""
import json

from tests.support.authoring_fixture import AuthoringFixture
from tests.support.quality.quality_support import Lab
from tests.support.quality.knowledge import asset
from tests.support.quality.admission import qualified
from tests.support.models.requirements import BACKUP, PRIMARY, RECEIPT, replay
from tests.support.models.tool_stream import DECOY, LEAKS


def bind(lab, tool, strict, automatic=False):
    server = asset(lab, "POST", "/mcp/servers", dict(name="回执测试", endpoint=tool.url + "/mcp",
                   token="test-mcp-credential", tools=[tool.echo]))
    lab.agent = lab.new_agent(dict(tools=[server["id"] + "/echo"]))
    agent = asset(lab, "GET", "/agents/" + lab.agent)
    path = "/workflows/" + agent["workflowId"]
    wf = asset(lab, "GET", path)
    answer = next(n for n in wf["graph"]["nodes"] if n["id"] == "answer")
    if automatic:
        answer["config"].update(backupTriggers=["invalidArguments"])
    else:
        answer["config"].update(toolPolicy=RECEIPT, onError=dict(mode="reply", text="失败时不可伪造成功"))
    if strict:
        answer["config"].update(toolCallMode="strict", backupModelId=BACKUP)
    else:
        answer["config"].update(toolCallMode="compat")
        settings = json.loads((lab.rt.dir / "model.json").read_text())
        settings["providers"]["deepseek"]["verify_text_tools"] = True
        lab.rt.write_config(settings)
    asset(lab, "PUT", path, dict(graph=wf["graph"], revision=wf["revision"]))
    lab.release = lab.register(lab.agent)
    lab.model.tool = True
    lab.model.reply = "工具已收到 测试回执"
    lab.model.answers["模拟工具"] = dict(content=[dict(type="text", text=lab.model.reply)], isError=False)


def check(lab, tool, strict):
    bind(lab, tool, strict)
    run = lab.turn("退款")["runId"]
    assert lab.wait(run)["request"]["status"] == "succeeded" and len(tool.calls) == 1
    candidate = qualified(lab)["candidateId"]
    history = replay(lab, candidate, run, [])
    original = [d for d in history["baseline"]["decisions"] if d["nodeId"] == "answer"]
    assert [d["resultSource"] for d in original] == ["history"] * 3
    primary, backup = [key.split("/")[1] for key in (PRIMARY, BACKUP)]
    forged = "不应写入决策的答复"

    def exercise(scenario, models, count, error=None):
        def respond(req):
            if not req.get("tools"):
                return {"intent": lab.model.intent} if "候选意图" in req["messages"][0]["content"] else lab.model.reply
            lab.model.tool = False
            if req["messages"][-1]["role"] == "tool":
                return {"after": LEAKS["kimi"], "mismatch": forged}.get(scenario, lab.model.reply)
            if scenario == "blocked" or (scenario == "switch" and req["model"] == primary):
                return LEAKS["glm"]
            if scenario == "skip":
                return forged
            if scenario in ("review", "disagree") and "原生函数调用" not in req["messages"][0]["content"]:
                payload = dict(name=req["tools"][0]["function"]["name"],
                               arguments=dict(text="测试回执" if scenario == "review" else DECOY))
                return "<tool_call>" + json.dumps(payload, ensure_ascii=False) + "</tool_call>"
            lab.model.tool = 2 if scenario == "twice" else 1
            return lab.model.reply

        lab.model.answers[""] = respond
        start = len(lab.model.posts)
        case = replay(lab, candidate, run, [dict(nodePath=["answer"])])
        posts = lab.model.posts[start:]
        assert len(tool.calls) == 1, "隔离回放不得重发原业务请求"
        body = json.dumps([case, posts], ensure_ascii=False)
        assert DECOY not in body and forged not in body
        assert [p["model"] for p in posts if p.get("tools")] == models * 2, scenario
        for side in (case["baseline"], case["candidate"]):
            assert side.get("error", {}).get("code") == error, (scenario, side.get("error"))
            calls = [d for d in side["decisions"] if d["nodeId"] == "answer"]
            assert [d["targetId"] for d in calls if d["type"] == "llm"] == models
            assert [d["resultSource"] for d in calls if d["type"] == "mcp"] == ["simulated"] * count
            if error:
                assert not side.get("outputs")
            else:
                assert calls[0]["error"]["code"] == ("MODEL_TOOL_BLOCKED" if strict else "MODEL_TOOL_CANDIDATE")
                assert side["outputs"][0]["text"] == lab.model.reply

    if not strict:
        exercise("review", [primary] * 3, 1)
        exercise("disagree", [primary] * 2, 0, "MODEL_TOOL_PROTOCOL")
        print("兼容模式下两侧按服务商设置复核，参数不一致不派发，候选正文未进入决策或后续请求。")
        return
    exercise("switch", [primary, backup, backup], 1)
    exercise("blocked", [primary, backup], 0, "MODEL_TOOL_BLOCKED")
    exercise("skip", [primary], 0, "MCP_CALL_REQUIRED")
    exercise("twice", [primary], 0, "MCP_CALL_LIMIT")
    exercise("mismatch", [primary, primary], 1, "MCP_RECEIPT_MISMATCH")
    exercise("after", [primary, primary], 1, "MODEL_TOOL_BLOCKED")
    # 同一发布版本的正常受理入口也必须按冻结策略切换。仅原始业务轮次接触回环工具。
    def original(req):
        if not req.get("tools"):
            return {"intent": lab.model.intent}
        lab.model.tool = req["model"] == backup
        return lab.model.reply if lab.model.tool else LEAKS["glm"]

    lab.model.answers[""] = original
    detail = lab.wait(lab.turn("再次核对")["runId"])
    assert detail["request"]["status"] == "succeeded" and len(tool.calls) == 2
    calls = [c for c in detail["calls"] if c["nodeId"] == "answer"]
    assert [c["targetId"] for c in calls if c["type"] == "llm"] == [primary, backup, backup]
    assert not calls[0]["reusable"] and DECOY not in json.dumps(detail, ensure_ascii=False)
    print("质量回放双侧通过历史复用、首轮切换、双阻断、漏调、超量、回执不符、派发后阻断，原工具未重发。")


def check_optional(lab, tool):
    # 自动模式也可以显式选择参数错误时切换。主模型发送文本，工具契约要求整数。
    tool.echo["inputSchema"]["properties"]["text"] = {"type": "integer"}
    bind(lab, tool, True, automatic=True)
    lab.model.tool = False
    lab.model.reply = "请补充订单号"
    run = lab.turn("需要核对订单")["runId"]
    assert lab.wait(run)["request"]["status"] == "succeeded"
    candidate = qualified(lab)["candidateId"]
    primary, backup = [key.split("/")[1] for key in (PRIMARY, BACKUP)]

    def respond(req):
        if not req.get("tools"):
            return {"intent": lab.model.intent}
        lab.model.tool = req["model"] == primary
        return lab.model.reply

    def confirm(side, events):
        assert not side.get("error"), side.get("error")
        attempts = [d for d in events if d["nodeId"] == "answer"]
        trace = [(d["type"], d.get("error", {}).get("code")) for d in attempts]
        assert [(d["type"], d["targetId"]) for d in attempts] == [("llm", primary), ("llm", backup)], trace
        assert attempts[0]["error"]["code"] == "MCP_ARGUMENTS"
        assert side["outputs"][0]["text"] == lab.model.reply
        assert not tool.calls

    lab.model.answers[""] = respond
    live = lab.wait(lab.turn("重新核对")["runId"])
    confirm(live["request"], live["calls"])
    case = replay(lab, candidate, run, [dict(nodePath=["answer"])])
    for side in (case["baseline"], case["candidate"]):
        confirm(side, side["decisions"])
    print("自动模式的已发布 Agent 和双侧回放均在派发前按参数错误切换，工具实收为零。")


def run():
    tool = AuthoringFixture()
    try:
        with Lab(seed=False) as lab:
            check_optional(lab, tool)
    finally:
        tool.close()
    for strict in (True, False):
        tool = AuthoringFixture()
        try:
            with Lab(seed=False) as lab:
                check(lab, tool, strict)
        finally:
            tool.close()


if __name__ == "__main__":
    run()

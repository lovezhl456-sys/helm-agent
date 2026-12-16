"""用纯 Python 检查 Helm 出行场景的选路和实际回执，不依赖本机业务数据库。"""
import importlib
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples" / "mobility"))
import configure
import turns


def policy_examples():
    total = 0
    for name in configure.SCENARIOS:
        scenario = importlib.import_module(name)
        # 同时验证发布到函数中心的代码，防止部署时遗漏某个业务常量或辅助函数。
        published = {}
        exec(configure.policy_code(scenario), published)
        for title, facts, emotion, history, expected in scenario.CASES:
            route, reason, guidance = scenario.decide(facts, emotion, history)
            assert (route == expected and reason and guidance), (name, title, route, expected)
            # 用例直接传入的 history 表示已经判定为同一事项的有效记录。
            probe = {"facts": {"relation": "same", **facts} if history else facts, "original": "本轮提问",
                     "system": {"rewrite": "还原指代后的诉求", "emotion": emotion}, "session": {"sceneHistory": history}}
            plan = published["main"](probe)
            assert plan["route"] == expected and plan["reason"] and plan["guidance"], (name, title, plan)
            total += 1
    return total


def history_checks():
    history = [{"route": "charge", "outcome": "previewed", "detail": "已提供费用预览", "refs": ["C81002"]}]
    values = {"facts": {"relation": "same"}, "original": "那笔呢？", "system": {
        "rewrite": "用户询问 C81002 的费用", "emotion": {"label": "anxious"}}, "session": {"sceneHistory": history}}

    def choose(facts, emotion, prior):
        return ("follow_up" if prior else "new"), emotion["label"], "核对费用"

    plan = turns.select_case(values, choose)
    assert (plan["route"], plan["priorOutcome"], plan["lookupQuestion"]) == ("follow_up", "previewed", values["system"]["rewrite"])
    assert plan["refs"] == ["C81002"]
    mixed = dict(values["system"], rewrite="查一下 C81002 和 C81099 的费用")
    invented = turns.select_case(dict(values, system=mixed), choose)
    assert invented["lookupQuestion"] == values["original"] and invented["refs"] == []
    new_order = "另一笔 C81006 的费用呢？"
    switched = turns.select_case(dict(values, original=new_order), choose)
    assert (switched["route"], switched["continues"], switched["refs"], switched["lookupQuestion"]) == ("new", False, ["C81006"], new_order)
    new_topic = turns.select_case(dict(values, facts={"relation": "new"}), choose)
    assert not new_topic["continues"] and new_topic["lookupQuestion"] == values["original"] and not new_topic["refs"]

    receipt = {"origin": {"workflowId": "fee-query"}, "terminals": ["actual_exit"], "outputs": ["核对到了支付记录"]}
    selected = {"kind": "intent", "condition": {"intent": plan["route"]}, "workflow": {"workflowId": "fee-query"}}
    data = {"message": {"routePlan": plan, "sceneResult": receipt}, "session": {"sceneHistory": history * 6}, "selected": selected}
    after = turns.record_case(data)["history"]
    assert len(after) == 6 and after[:-1] == history * 5
    assert after[-1]["outcome"] == "actual_exit" and after[-1]["detail"] == "核对到了支付记录"
    assert turns.record_case(dict(data, selected={"kind": "default"}))["history"] == history * 6
    clarifying = dict(data, selected={"kind": "default"}, message={"routePlan": dict(plan, continues=False)})
    assert turns.record_case(clarifying)["history"] == history * 6
    # 选边和子流程回执不一致、没有实际结束节点时，不应写入编造的处理记录。
    for broken in (dict(receipt, origin={"workflowId": "other"}), dict(receipt, terminals=[])):
        try:
            turns.record_case(dict(data, message={"routePlan": plan, "sceneResult": broken}))
        except ValueError:
            continue
        raise AssertionError("错误回执被记录：" + str(broken))


def fee_preview_checks():
    # 原话“看不到取消费”和“已经看到报价”应能通过同一份语义结果进入不同出口。
    graph = {"nodes": [], "edges": [configure.edge("original", "check_2", "decision")]}
    configure.update_child(graph, "cancellation_fee_preview")
    configure.update_child(graph, "cancellation_fee_preview")
    edges = {e["route"].get("value", "unknown"): e for e in graph["edges"]}
    assert len(graph["edges"]) == 3
    for quote, target in (("missing", "positive"), ("visible", "negative")):
        facts = {"intent": "cancellation_fee_preview", "relation": "unknown", "quote": quote}
        inputs = {"facts": facts, "original": "费用提示", "system": {}, "session": {}}
        plan = turns.select_case(inputs, importlib.import_module("cancel").decide)
        assert plan["facts"]["quote"] == quote
        assert edges[quote]["route"]["field"] == "message.routePlan.facts.quote" and edges[quote]["to"] == target
    assert edges["unknown"]["route"] == {"kind": "default"} and edges["unknown"]["to"] == "decision"


if __name__ == "__main__":
    count = policy_examples()
    history_checks()
    fee_preview_checks()
    print(f"五个场景的 {count} 组选路、发布代码和跨轮回执检查通过。")

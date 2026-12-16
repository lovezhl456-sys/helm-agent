"""五个出行客服场景共用的本轮上下文与处理记录。"""
import re


def reference_ids(text):
    return sorted(set(re.findall(r"(?<![A-Za-z0-9_-])(?:TS|[ABCD])[0-9]{4,}(?![A-Za-z0-9_-])", text.upper())))


def select_case(inputs, decide):
    facts = inputs["facts"]
    original = inputs["original"]
    system = inputs["system"]
    rewrite = system.get("rewrite") or original
    emotion = system.get("emotion") or {}
    history = inputs["session"].get("sceneHistory", [])[-6:]
    refs = reference_ids(original)
    continues = facts.get("relation") == "same"
    # 更换同类订单或回执时以用户明确报出的编号为准。
    for prefix in (("A", "B", "C"), "TS", "D"):
        current = {ref for ref in refs if ref.startswith(prefix)}
        if not current:
            continue
        previous = next(({ref for ref in item.get("refs", []) if ref.startswith(prefix)}
                         for item in reversed(history) if any(ref.startswith(prefix) for ref in item.get("refs", []))), set())
        if previous and current.isdisjoint(previous):
            continues = False
    prior = history if continues else []
    route, reason, guidance = decide(facts, emotion, prior)
    # 只读查询可以承接同一事项的已知编号。改写中凭空多出的编号不能作为查单依据。
    confirmed = {ref for item in prior for ref in item.get("refs", [])}
    rewritten_refs = reference_ids(rewrite)
    can_carry = set(rewritten_refs).issubset(confirmed)
    query = rewrite if not refs and can_carry else original
    carried_refs = refs or (rewritten_refs if can_carry else [])
    return {"route": route, "reason": reason, "guidance": guidance, "facts": facts,
            "priorOutcome": prior[-1]["outcome"] if prior else "", "continues": continues,
            "lookupQuestion": query, "refs": carried_refs}


def record_case(inputs):
    message = inputs["message"]
    plan = message["routePlan"]
    selected = inputs["selected"]
    receipt = message.get("sceneResult", {})
    history = inputs["session"].get("sceneHistory", [])
    if selected.get("kind") != "intent":
        # 澄清或意图节点降级均没有新的业务回执，保留原事项的已核实记录。
        return {"history": history[-6:]}
    if not plan["continues"]:
        history = []
    route = selected["condition"]["intent"]
    origin, binding = receipt.get("origin", {}), selected.get("workflow", {})
    if (not route or route != plan["route"] or not binding.get("workflowId")
            or origin.get("workflowId") != binding["workflowId"]
            or origin.get("revision") != binding.get("revision")):
        raise ValueError("所选流程与实际返回的流程不一致")
    terminals = receipt.get("terminals", [])
    if not isinstance(terminals, list) or not terminals or not all(isinstance(k, str) and k.strip() for k in terminals):
        raise ValueError("业务流程缺少实际到达的结束节点")
    if not isinstance(receipt.get("outputs"), list) or len(receipt["outputs"]) != len(terminals):
        raise ValueError("子流程出口与实际返回数量不一致")
    detail = " ".join(str(item) for item in receipt["outputs"])[:360]
    report = {"route": route, "outcome": "+".join(terminals), "detail": detail, "refs": plan["refs"]}
    return {"history": history[-5:] + [report]}

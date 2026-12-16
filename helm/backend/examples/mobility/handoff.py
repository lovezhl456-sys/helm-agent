GUIDE = """从改写后的本轮诉求识别用户现在想做什么。中性的「找个人」和「还是找个人吧」都可标为 handoff_first_once；是否已做过挽留由后续业务规则看实际处理记录。拒绝自助、只要真人或明确要求跳过提问才标 handoff_direct。询问排队时长、状态、断线续接选 handoff_queue_status，即使用户同时抱怨等得久。安全优先仅适用于当前行程风险或尚需核实的本人账号异常。安全词出现在假设、引用、否定或已结束的描述中，不足以标记正在发生的风险。上一轮给过入口不等于进入队列。短句「还要多久」「那边有人吗」须根据改写区分询问接续和一次新请求。如果用户转而明确同意当前 AI 先帮忙，标 accept_ai；普通致谢和其他业务归 other。"""

FIELDS = {
    "intent": "handoff_first_once（一般找人或转而接受AI）、handoff_direct（明确不要自助）、handoff_queue_status（问排队或续接）、handoff_priority_safety（当前人身或账号风险）或 other。",
    "relation": "same 表示延续同一问题，new 表示明确换事项、换人或新问题，unknown 表示无从判断。代词和简短补充不能据此判为 new。",
    "preference": "person（想找人，含委婉请求）、decline_ai（明确拒绝自助、追问或挽留）、accept_ai（明确改为同意当前AI先帮忙）、queue（仅查询已尝试的转接、排队或掉线接续）或 none。",
    "risk": "active（当前行程中仍有人身威胁）、account（用户本人正在核实被盗或非本人操作）、resolved（明确已经脱险或疑虑得到澄清）、none。仅从本轮所问的当前事实提取。",
}

FIRST = "handoff_first_once"
DIRECT = "handoff_direct"
QUEUE = "handoff_queue_status"
SAFETY = "handoff_priority_safety"
PERSON_PATHS = {FIRST, DIRECT, QUEUE, SAFETY}
OFFERED = {"retention_ask", "retention_known", "repeat_handoff"}


def decide(facts, emotion, history):
    intent = facts.get("intent", "other")
    preference = facts.get("preference", "none")
    risk = facts.get("risk", "none")
    if risk in {"active", "account"}:
        return SAFETY, "本轮报告了仍需处理的人身或账号风险。", "先走相应的安全交接，省去挽留和普通排队追问。"
    if intent not in PERSON_PATHS:
        return "other", "本轮没有转人工或查询接续的诉求。", "回应本轮实际问题，只在意图不清时问一句。"
    if preference == "accept_ai":
        return FIRST, "用户本轮主动选择让 AI 先协助。", "承接其明确选择，利用已知问题开始帮助，不再重复邀请或声称已在排队。"
    if preference == "queue" or intent == QUEUE:
        if any(item.get("outcome") == "queue_interrupted" for item in history):
            return QUEUE, "用户继续追问上一次中断的人工会话。", "沿用已知中断情况，说明怎样在原渠道核对接续；只有原渠道能显示实际队列。"
        return QUEUE, "当前要核对人工接续状态。", "区分用户自述的排队和真实回执。先答状态查询，避免再做挽留。"
    if preference == "decline_ai" or intent == DIRECT:
        return DIRECT, "用户明确拒绝继续自助。", "直接给原服务渠道的人工入口方向，省去追问和可选自助建议。"
    if risk == "resolved" and any(item.get("route") == SAFETY for item in history):
        return DIRECT, "此前走过安全交接，用户已说明风险结束并继续找人。", "接受本轮更新，引导其找人工跟进原问题，省去重复安全追问。"
    if intent == SAFETY and preference != "person":
        return "other", "本轮尚无正在发生的风险或明确找人要求。", "只确认一个会影响下一步的事实，不把假设、引用或过去的风险当作当前事件。"
    if any(item.get("outcome") == "ai_opt_in" for item in history):
        return DIRECT, "用户此前已选择过 AI 帮助，本轮改为找人工。", "承接这次选择直接给出人工入口，省去再次邀请自助。"
    if any(item.get("outcome") in OFFERED or item.get("route") in {DIRECT, QUEUE} for item in history):
        return DIRECT, "同一事项已经给过挽留或人工入口，本轮再次要求找人。", "尊重这次选择，给最短人工入口方向，省去再次挽留。"
    if emotion.get("label") in {"frustrated", "angry"} and emotion.get("intensity") == "high":
        return DIRECT, "用户要求找人，同时表达了强烈不满。", "先简短回应不便，再直接指向人工入口，省去额外自助步骤。"
    return FIRST, "本轮请求人工，同一事项尚未提供过可选帮助。", "可以给一次具体且能跳过的帮助，同时直接说明怎样找人工。"


CASES = [
    ("首次平静找人", {"intent": FIRST, "preference": "person"}, {"label": "neutral", "intensity": "low"}, [], FIRST),
    ("同一请求强烈不满", {"intent": FIRST, "preference": "person"}, {"label": "frustrated", "intensity": "high"}, [], DIRECT),
    ("一般着急仍保留一次选择", {"intent": FIRST, "preference": "person"}, {"label": "anxious", "intensity": "medium"}, [], FIRST),
    ("给过挽留再委婉找人", {"intent": FIRST, "preference": "person", "relation": "same"}, {"label": "neutral"}, [{"route": FIRST, "outcome": "retention_known"}], DIRECT),
    ("已进入接续处理仍只问多久", {"intent": QUEUE, "preference": "queue"}, {"label": "angry", "intensity": "high"}, [{"route": QUEUE, "outcome": "queue_interrupted"}], QUEUE),
    ("排队期间出现本人账号异常", {"intent": QUEUE, "risk": "account"}, {"label": "neutral"}, [{"route": QUEUE, "outcome": "queue_existing"}], SAFETY),
    ("风险解除后找人工跟进", {"intent": FIRST, "preference": "person", "risk": "resolved"}, {}, [{"route": SAFETY, "outcome": "risk_now"}], DIRECT),
    ("用户主动改选自助", {"intent": FIRST, "preference": "accept_ai"}, {"label": "frustrated", "intensity": "high"}, [{"route": DIRECT, "outcome": "quiet_handoff"}], FIRST),
    ("试过自助后平静改找人工", {"intent": FIRST, "preference": "person"}, {"label": "neutral"}, [{"route": FIRST, "outcome": "ai_opt_in"}], DIRECT),
    ("历史挽留和语气不制造本轮求助", {"intent": "other"}, {"label": "angry", "intensity": "high"}, [{"route": FIRST, "outcome": "retention_ask"}], "other"),
]

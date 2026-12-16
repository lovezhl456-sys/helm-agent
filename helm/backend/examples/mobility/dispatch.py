GUIDE = """依据多轮改写辨认司机本轮要解决的事。先区分页面出现的账号阻断、定位/服务区异常、仅某种订单收不到、普通无单、已排查仍无效与其余事项。只凭在线时长或「是不是被限流」不能判断账号异常。司机沿用的是哪项排查，可从改写和原话指代还原；只有司机本人表示试过、核对过或反馈了结果才可写成已做。「你说要查」「还是一单没有」没有说明执行过。「都试过了还是没单」是 several_tried。「现在首页刚跳出待审核」属于新事实；否定、转述、已经排除或只是重复先前提示都不算新异常。司机单纯不满不能产生故障证据。"""

FIELDS = {
    "intent": "dispatch_eligibility（司机端明确限制或查资格）、dispatch_geo_device（地图偏差或服务区）、dispatch_preferences（特定单型或偏好）、dispatch_general_wait（普遍等单）、dispatch_evidence_review（明确希望复核已做的排查或补充之前索取的复核线索）、other（无关、单纯问候）。",
    "relation": "same 表示同一车、同一事项的排查或续答，new 表示明确换了车辆、账号或事情，unknown 表示无从判断。承接上一轮的省略表达不能因为缺主语就填 new。",
    "newFinding": "block（新出现或首次明确的账号阻断、资格提示），geo（首次明确地图漂移或区域异常），type（新发现只缺一类订单或目标单型未开启），none。已排除、重复描述旧问题、猜测限流、只谈情绪均选 none。",
    "feedback": "last_tried（明确照上一步查过或操作过，仍未解决），several_tried（明确做过多项检查仍无单），all_normal（可接单、地图和服务区、目标单型三项均已由司机明确核对正常），wants_review（主动要人工或原司机端进一步复核无单），supplement（对上轮复核材料的补充），resolved（明确已恢复并结束求助），none（只在等、未说做过、首次陈述或未知）。",
}

ACCOUNT = "dispatch_eligibility"
GEO = "dispatch_geo_device"
PREF = "dispatch_preferences"
WAIT = "dispatch_general_wait"
REVIEW = "dispatch_evidence_review"
DIAGNOSTICS = {ACCOUNT, GEO, PREF, WAIT}
FINDING_ROUTES = {"block": ACCOUNT, "geo": GEO, "type": PREF}
CHECKS = {
    "ask_readiness", "ask_location", "ask_preference", "collect_for_support", "dispatch_block",
    "dispatch_geo", "dispatch_preference", "dispatch_conflict", "geo_align", "geo_eliminate",
    "geo_eligibility_first", "pref_switch", "pref_supported", "pref_narrow", "pref_eligibility",
    "status_pause", "status_review", "status_conflict",
}

EXTRA = [{
    "intent": REVIEW,
    "name": "接不到单 · 排查记录复核",
    "description": "司机明确要求进一步复核，或已按建议排查仍无单。沿用实际处理记录，整理可提交给原司机端支持的线索。只有用户明确确认过的步骤才列为已做。",
    "branches": [
        ("status_conflict", "check_discrepancy", "对齐两处状态的核对记录", "将同一车辆、同一时间的两处页面状态分别写清来源。只留脱敏提示和出现时间，交由原司机端支持核实；原因仍待核对。"),
        ("geo_align", "review_location", "整理定位与服务区排查结果", "分别整理司机实际确认的地图位置表现和区域提示。只记录到区县及大致时段；避免再要求检查已经核实的权限。可从原司机端支持入口反馈。"),
        ("pref_supported", "review_type", "整理未收到的订单类型", "沿用已经开启的目标单型，整理同一时段其他类型是否有单、所选车辆和脱敏页面提示。把未知项留空，由原司机端进一步核对。"),
        ("review_packet", "review_update", "补充既有复核材料", "把本轮新提供的时段、区县或页面提示合入已有材料，只补一个仍关键的空项。原平台是否已经受理，以该渠道回执为准。"),
        ("review_update", "review_update_again", "继续补充同一份记录", "承接上轮已记录的内容，用本轮材料更新原反馈。资料齐备时提示到原司机端支持核对，避免重复排查或虚构回执。"),
        ("*", "review_packet", "整理已核实的排查记录", "可按「发生时段、区县、司机端状态、本人已做的步骤及结果」整理可自行反馈的简短记录。优先沿用已有信息，只补最关键的一项。通过原司机端支持提交；不能据此判断限流或承诺恢复。"),
    ],
}]


def decide(facts, emotion, history):
    intent = facts.get("intent", "other")
    feedback = facts.get("feedback", "none")
    finding = facts.get("newFinding", "none")
    if feedback == "resolved":
        return "other", "司机表示已经恢复，本轮结束这项求助。", "简短回应，结束重复排查。"
    if intent not in DIAGNOSTICS and intent != REVIEW:
        return "other", "当前没有正在处理的无单问题。", "仅回应本轮诉求；单纯问候时邀请司机描述遇到的情况。"
    if finding in FINDING_ROUTES:
        return FINDING_ROUTES[finding], "本轮补充了会改变排查方向的具体页面或单型信息。", "优先核对司机刚报告的线索，保留已完成的检查，避免根据等单时长推断后台原因。"
    previous = history[-1] if history else {}
    checks = [item for item in history if item.get("route") in DIAGNOSTICS and item.get("outcome") in CHECKS]
    if previous.get("route") == REVIEW and feedback in {"supplement", "last_tried", "several_tried", "wants_review"}:
        return REVIEW, "本轮正在补充上一轮复核材料。", "沿用已说过的操作和提示，把新材料补进同一份记录。"
    if feedback == "wants_review":
        return REVIEW, "司机明确要求原渠道进一步复核。", "整理其确认过的线索，直接说明原司机端反馈路径。"
    if feedback in {"all_normal", "several_tried"} or (
        previous.get("outcome") == "collect_for_support" and intent in {WAIT, REVIEW}
    ):
        return REVIEW, "司机已经核对了多项内容，或上轮已完成常规排查。", "简要复述已由司机证实的结果，仅补反馈所需的关键线索。"
    frustrated = emotion.get("label") in {"frustrated", "angry", "anxious"} and emotion.get("intensity") == "high"
    if feedback == "last_tried" and checks:
        if frustrated:
            return REVIEW, "司机反馈刚才的排查无效，并明确表达了强烈负面情绪。", "回应其已做的尝试，停止循环自查，整理原渠道可核对的反馈。"
        if previous.get("outcome") == "geo_eliminate":
            return WAIT, "上轮已排除定位和服务区，本轮仍在等单。", "沿用区位已核对的事实，只看接单状态和目标单型中尚未确认的一项。"
        if intent == WAIT and previous.get("route") in {ACCOUNT, GEO, PREF}:
            return previous["route"], "本轮是对上次专项排查的续答，尚无新的故障线索。", "只核对上一项操作后页面具体怎样变化，已经证实的项目跳过。"
    if intent == REVIEW:
        if feedback == "supplement" and any(item.get("route") == REVIEW for item in history):
            return REVIEW, "司机在补充同一事项已有的复核记录。", "按本轮新线索更新已知材料。"
        return WAIT, "尚缺司机要求复核或已执行排查的事实。", "用一个问题确认当前页面或已试过的步骤，避免把单纯等待写成操作无效。"
    return intent, "按本轮明确的无单诉求进入对应排查。", "只问一个能决定下一步的事实，已核实的项目沿用原结果。"


CASES = [
    ("首次强烈不满但没做过检查", {"intent": WAIT}, {"label": "angry", "intensity": "high"}, [], WAIT),
    ("助手只提出检查不当作已试", {"intent": WAIT, "feedback": "none"}, {"label": "frustrated", "intensity": "high"}, [{"route": WAIT, "outcome": "ask_readiness"}], WAIT),
    ("平静反馈上步无效", {"intent": WAIT, "feedback": "last_tried"}, {"label": "neutral", "intensity": "low"}, [{"route": WAIT, "outcome": "ask_readiness"}], WAIT),
    ("同样排查无效并强烈不满", {"intent": WAIT, "feedback": "last_tried"}, {"label": "frustrated", "intensity": "high"}, [{"route": WAIT, "outcome": "ask_readiness"}], REVIEW),
    ("同样情绪和反馈尚无上轮处理", {"intent": WAIT, "feedback": "last_tried"}, {"label": "frustrated", "intensity": "high"}, [], WAIT),
    ("已做多项仍无单", {"intent": WAIT, "feedback": "several_tried"}, {"label": "neutral"}, [{"route": PREF, "outcome": "pref_supported"}], REVIEW),
    ("综合排查后特意改问资格", {"intent": ACCOUNT}, {"label": "neutral"}, [{"route": WAIT, "outcome": "collect_for_support"}], ACCOUNT),
    ("地图排除后继续普遍无单", {"intent": GEO, "feedback": "last_tried"}, {"label": "unknown"}, [{"route": GEO, "outcome": "geo_eliminate"}], WAIT),
    ("专项排查后省略所指步骤", {"intent": WAIT, "feedback": "last_tried"}, {"label": "neutral"}, [{"route": PREF, "outcome": "pref_supported"}], PREF),
    ("复核期间新出现审核提示", {"intent": WAIT, "feedback": "several_tried", "newFinding": "block"}, {"label": "angry", "intensity": "high"}, [{"route": REVIEW, "outcome": "review_packet"}], ACCOUNT),
    ("根据实际复核上下文接收补充", {"intent": REVIEW, "feedback": "supplement"}, {}, [{"route": REVIEW, "outcome": "review_packet"}], REVIEW),
    ("已正常接单并结束", {"intent": WAIT, "feedback": "resolved"}, {"label": "positive"}, [{"route": GEO, "outcome": "geo_align"}], "other"),
    ("非本业务不会被情绪带进复核", {"intent": "other", "feedback": "none"}, {"label": "angry", "intensity": "high"}, [{"route": WAIT, "outcome": "collect_for_support"}], "other"),
]

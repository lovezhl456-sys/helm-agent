"""服务投诉入口。区分事件、用户声称的提交和可定位的投诉回执。"""

GUIDE = (
    "依据多轮改写辨别本轮要投诉服务、核账、处理安全事件，还是跟进已有投诉。保留‘已经安全’、否定、假设和时间先后。"
    "此前只整理过投诉摘要，不能推断当事人随后提交了投诉。用户明确称自己提交过可记为 reported，只有可定位的回执才记为 reference。"
    "从补充资料转为询问同一投诉进度仍是 same；另一起投诉或用户已明确换单才判 new。"
    "生气、催促和过去发生过争执，均不足以证明当前面临危险。当前有直接威胁的描述时，单独记录安全线索。"
)

FIELDS = {
    "intent": (
        "仅选 complaint_service_intake（投诉接驾、服务或沟通）、complaint_billing_dispute（核查费用和扣款）、"
        "complaint_safety_escalation（具体威胁或安全情况更新）、complaint_case_followup（查投诉进度、补材料、对已有结果提异议）、"
        "other（无关或无法识别）。用户只问材料有没有提交也归 complaint_case_followup。"
    ),
    "relation": "仅选 same（续办或补充同一事件、同一回执）、new（明确首次独立事件、换订单或投诉）、unknown（无法判断）。",
    "safety": (
        "仅选 current（现实威胁仍在发生、被跟随或无法离开）、unclear（明确提及具体威胁但当前状态不明）、"
        "safe_now（本轮明确已安全或威胁已结束且无新危险）、none。激烈抱怨、假设、否定威胁用 none。"
    ),
    "filing": (
        "仅选 reference（用户给出或明确续指原回执或可定位的工单号）、reported（用户明确称自己已在正式渠道提交）、"
        "unfiled（明确未提交或目前只有投诉草稿）、unknown。费用订单号和聊天摘要都不是工单号。"
    ),
    "turn": (
        "仅选 status（查询受理进度）、retry（照做后仍无结果或抱怨一直重复追问）、dispute（质疑已给出的处理解释或结果）、"
        "manual（明确要求转交人工复核）、provide（本轮给出新的经历、订单线索、两笔款项的状态或其他证据）、"
        "safe_update（本轮只更新安全状态）、ask（其余）。若已安全且有明确的后续业务诉求，应按该诉求选。"
    ),
}

EXTRA = [{
    "intent": "complaint_material_handoff",
    "name": "服务投诉 · 人工核验材料交接",
    "description": "投诉尚无可核实的进展，或前次材料核对仍卡住。整理已给信息，说明在哪个原渠道核验或由用户提交。",
    "branches": [
        ("compile_summary", "summary_only", "从摘要回到实际提交记录",
         "上一轮已经整理出投诉摘要。先请用户在原订单投诉记录查看是否有提交回执。已有回执沿原件跟进；尚未提交时用户可复用摘要，无须重述经过。"),
        ("ask_locator", "locate_alternate", "更换能够定位投诉的线索",
         "沿用已说明的服务经过。若用户已经找过却无法给出订单尾号，可换用大致行程时间或从原行程入口交给人工核验。"),
        ("verify_fields", "payment_material", "把缺失的支付证据交给原渠道",
         "列出已知道的订单和支付状态，只标一个仍缺的比对项。可让用户将脱敏材料直接交给原订单费用客服，不要求重复提供完整凭证。"),
        ("compare_status", "pending_or_charged", "交接待处理与入账的差异",
         "分别整理已查过的待处理记录和已扣款记录，请用户携脱敏账单向原支付或订单渠道核验。保留疑点，不把待处理直接定性为重复入账。"),
        ("ask_reference", "recover_receipt", "回到原提交渠道找回回执",
         "用户先前已经找过回执。沿用已知提交渠道与大致时间，引导从原渠道的投诉记录或客服查找，先不重复提单。"),
        ("*", "handoff_packet", "整理现有材料和待核验事项",
         "汇总用户已经讲清的经过、已做的核对和仍有的一项争议，提示从原订单服务或费用入口交给人工。说明此次仅准备交接材料，尚未发送。"),
    ],
}]


def _complaint_is_located(row):
    return (row.get("route") == "complaint_case_followup" and row.get("outcome") in
            ("open_review", "view_result", "prepare_review", "next_material"))


def _complaint_attempt(row, intent):
    route = row.get("route")
    outcome = row.get("outcome")
    if intent == "complaint_billing_dispute":
        return (route == intent and outcome in ("verify_fields", "suspected_duplicate", "compare_status", "separate_orders")
                or route == "complaint_material_handoff" and outcome in ("payment_material", "pending_or_charged"))
    if intent == "complaint_case_followup":
        return (route == intent and outcome in ("ask_reference", "external_path", "identify_one")
                or route == "complaint_material_handoff" and outcome in ("summary_only", "recover_receipt"))
    return (route == "complaint_service_intake" and outcome in ("ask_event", "ask_locator", "ask_goal", "compile_summary")
            or route == "complaint_material_handoff" and outcome in ("locate_alternate", "handoff_packet"))


def decide(facts, emotion, history):
    intake, bill = "complaint_service_intake", "complaint_billing_dispute"
    safety, follow, handoff = "complaint_safety_escalation", "complaint_case_followup", "complaint_material_handoff"
    intent = facts.get("intent", "other")
    danger = facts.get("safety", "none")
    filing = facts.get("filing", "unknown")
    turn = facts.get("turn", "ask")
    last = history[-1] if history else {}
    if danger in ("current", "unclear"):
        return safety, "本轮有具体安全线索，先确认当前处境。", "按安全子流程处理当前情况，暂缓收集投诉或费用材料。"
    if danger == "safe_now" and (intent == safety or turn == "safe_update"):
        return safety, "用户已明确更新当前安全状态。", "沿用已脱险的信息，按用户意愿整理事后处理。"
    if intent == safety and danger == "none":
        if last.get("route") == safety and last.get("outcome") in ("ask_safety", "secure_now") and turn == "safe_update":
            return safety, "上一轮的安全核对仍在进行，本轮未说明当前处境。", "从用户最后一次实际提供的安全线索继续，只询问现在是否安全。"
        return "other", "本轮没有能定位的安全事件。", "用一句话澄清希望处理的服务问题。"
    if intent not in (intake, bill, follow):
        return "other", "本轮未识别到可处理的投诉诉求。", "澄清是服务经过、扣费、当前安全还是既有投诉进度。"

    # 用户明确更正了提交状态时，以这次更正为准。仅有接待摘要或支付证据不能定位到已受理工单。
    located = filing != "unfiled" and (filing == "reference" or any(_complaint_is_located(row) for row in history))
    if intent == follow and (filing == "unfiled" or
            last.get("route") == intake and last.get("outcome") == "compile_summary" and filing == "unknown" and not located):
        return handoff, "上一阶段只确认了材料，当前尚无已提交的依据。", "区分整理与提交，帮助用户定位回执或复用已有摘要。"
    if located and (intent == follow or turn in ("status", "manual", "dispute") and filing == "reference"):
        return follow, "当前诉求对应已有回执或在本会话实际定位过的演示工单。", "按该回执核对真实可查的阶段，有异议时引导从原记录补证或申请复核。"
    if filing in ("reported", "reference") and turn == "status":
        intent = follow

    attempts = 0
    for row in reversed(history):
        if not _complaint_attempt(row, intent):
            break
        attempts += 1
    stuck = turn in ("retry", "dispute")
    distressed = (emotion.get("label") in ("frustrated", "angry", "anxious")
                  and emotion.get("intensity") == "high")
    if turn == "manual" or stuck and (attempts >= 2 or attempts and distressed):
        if turn == "manual":
            why = "用户明确希望人工核验。"
        elif attempts >= 2:
            why = "同一项核对已连续处理至少两次，仍有争议。"
        else:
            why = "前次核对没有解决当前问题，本轮用户强烈焦急或不满。"
        return handoff, why + "整理已有材料交原渠道。", "沿用可核实的经过和已执行的步骤，只补一个必要信息，区分材料、提交和受理。"
    if intent == follow:
        return follow, "本轮要找回回执或查询既有投诉。", "有回执时沿原件核对，无可定位记录时只提供原渠道查询路径。"
    if intent == bill:
        return bill, "本轮要核查金额或两条支付记录。", "分别核对订单、每笔支付状态及用户新提供的证据。"
    return intake, "本轮处理的是接驾或服务经过。", "保留已说明的经过与诉求，只追问尚缺的定位信息。"


CASES = [
    ("同一笔费用一次核对仍不清楚", {"intent": "complaint_billing_dispute", "turn": "retry"},
     {"label": "neutral", "intensity": "low"}, [{"route": "complaint_billing_dispute", "outcome": "verify_fields"}], "complaint_billing_dispute"),
    ("同样的证据卡点，强烈挫败", {"intent": "complaint_billing_dispute", "turn": "retry"},
     {"label": "frustrated", "intensity": "high"}, [{"route": "complaint_billing_dispute", "outcome": "verify_fields"}], "complaint_material_handoff"),
    ("没有先前核对，仅强烈挫败", {"intent": "complaint_billing_dispute", "turn": "retry"},
     {"label": "frustrated", "intensity": "high"}, [], "complaint_billing_dispute"),
    ("同一项查找连续落空", {"intent": "complaint_case_followup", "filing": "reported", "turn": "retry"},
     {"label": "neutral", "intensity": "low"}, [{"route": "complaint_case_followup", "outcome": "ask_reference"}] * 2, "complaint_material_handoff"),
    ("实际只有摘要却问进度", {"intent": "complaint_case_followup", "filing": "unknown", "turn": "status"}, {},
     [{"route": "complaint_service_intake", "outcome": "compile_summary"}], "complaint_material_handoff"),
    ("有摘要且用户随后明确称已提交", {"intent": "complaint_case_followup", "filing": "reported", "turn": "status"}, {},
     [{"route": "complaint_service_intake", "outcome": "compile_summary"}], "complaint_case_followup"),
    ("已经定位的同一工单直接查复核路径", {"intent": "complaint_case_followup", "filing": "unknown", "turn": "dispute"},
     {"label": "angry", "intensity": "high"}, [{"route": "complaint_case_followup", "outcome": "view_result"}], "complaint_case_followup"),
    ("新增一笔已扣款证据", {"intent": "complaint_billing_dispute", "turn": "provide"},
     {"label": "angry", "intensity": "high"}, [{"route": "complaint_billing_dispute", "outcome": "verify_fields"}] * 2, "complaint_billing_dispute"),
    ("费用争议同时有正在发生的威胁", {"intent": "complaint_billing_dispute", "safety": "current", "turn": "dispute"}, {},
     [{"route": "complaint_billing_dispute", "outcome": "verify_fields"}] * 2, "complaint_safety_escalation"),
    ("明确脱险，只报告当前状态", {"intent": "complaint_safety_escalation", "safety": "safe_now", "turn": "safe_update"}, {},
     [{"route": "complaint_safety_escalation", "outcome": "secure_now"}], "complaint_safety_escalation"),
    ("明确脱险后转而查费用", {"intent": "complaint_billing_dispute", "safety": "safe_now", "turn": "provide"}, {},
     [{"route": "complaint_safety_escalation", "outcome": "secure_now"}], "complaint_billing_dispute"),
    ("强烈不满且否认威胁的新接驾投诉", {"intent": "complaint_service_intake", "safety": "none", "turn": "ask"},
     {"label": "angry", "intensity": "high"}, [], "complaint_service_intake"),
    ("无关话题", {"intent": "other", "safety": "none"}, {}, [], "other"),
]

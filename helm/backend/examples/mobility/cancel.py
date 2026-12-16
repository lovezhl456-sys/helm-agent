"""订单取消入口。办理取消、解释报价和核对实际扣款使用不同的凭据。"""

GUIDE = (
    "从多轮改写识别用户此刻想做的事，保留乘客或司机身份、订单是否已取消，以及报价与实际扣款的区别。"
    "同一订单从想取消到询价、再到确认，relation 都是 same。用户明确换单才丢开前单处理结果。"
    "明确换话题也标 new。之前已展示价格不代表用户同意，改写补入的‘确认’不能授权操作。"
    "‘还是那样’联系上轮辨别具体所指；提供了新的账单状态或金额时应识别为新证据。"
    "此处只提取诉求、阶段和反馈，不用语气推断订单已取消、收过费或业务已办理。"
)

FIELDS = {
    "quote": "仅选 missing、visible 或 unknown。用户说在取消确认页找不到、看不清费用提示或没有显示价格，填 missing。用户说已看到报价、读出了价格或只是不同意金额，填 visible。只想问贵不贵、有没有费用，尚未说页面显示情况，填 unknown。",
    "intent": (
        "仅选 passenger_cancel（乘客希望办理、确认或撤回取消）、driver_cancel（司机无法履约或办理取消）、"
        "cancellation_fee_preview（提交前询价、找不到费用提示、对预览报价不认可）、"
        "after_cancellation_followup（声称已取消后查询扣费、退款或账单异议）、other（无关或无法识别）。"
        "要求人工核对费用也按提交前或取消后选对应意图。"
    ),
    "relation": "仅选 same（续办同一订单，包括补证）、new（明确换单、换事项或明确首次独立问题）、unknown（无法判断）。",
    "phase": "仅选 before（还没提交取消）、cancelled（明确已取消）、in_trip（明确行程中）、unknown。‘想取消’不等于已取消。",
    "turn": (
        "仅选 act（当前想实际办理取消或肯定答复）、withdraw（只要求保留订单）、"
        "manual（明确要人工复核费用）、retry（按之前方法查看仍无结果，包括‘还是没有’）、"
        "dispute（明确不认可此前解释或报价）、provide（提供新的订单、金额、支付状态等实质证据）、"
        "ask（其他询问）。单纯生气、语气着急不属于 retry 或 dispute；‘不取消，只问费用’归 ask。"
    ),
}

EXTRA = [{
    "intent": "cancellation_charge_review",
    "name": "订单取消 · 费用复核",
    "description": "同单的取消预览或退款账本已经核对，问题仍悬而未决，或用户明确要求人工核对费用。",
    "branches": [
        ("positive", "missing_quote", "整理未显示的费用提示",
         "先确认该订单是否仍在取消预览页。把看不到提示的页面位置与已试步骤一起带到原订单客服，核实当次报价前先停在确认页。"),
        ("preview_required", "quoted_fee", "复核已展示的报价",
         "此前展示的是本次演示报价。把用户质疑的费用项目和页面显示的金额并列，交给原订单客服解释。该步骤不会授权取消。"),
        ("evidence", "ledger_conflict", "整理订单和支付记录的差异",
         "沿用之前查到的订单取消状态和支付侧已记账状态，只补仍缺的一项支付时间或脱敏凭证，由原订单客服核对同一笔款项。"),
        ("hold", "refund_pending", "复核退款处理中记录",
         "列出此前演示账本所示的退款处理中状态、用户最后查询的时间和支付渠道，请用户从原退款记录查询或申请进一步核验。"),
        ("recorded", "receipt_gap", "核对退款记录与实际入账",
         "把订单中的退款记录与支付渠道实际入账分开，沿用已提供的金额和时间，向原支付渠道核对是否为同一笔。"),
        ("*", "review_material", "准备费用复核材料",
         "保留这笔订单已核对的费用提示或退款记录，说明用户看到的差异和已经试过的步骤。只补一项能区分报价和扣款的信息，再引导到原订单客服。"),
    ],
}]


def _cancel_attempt(row, intent):
    route = row.get("route")
    outcome = row.get("outcome")
    if intent == "cancellation_fee_preview":
        return (route == intent and outcome in ("positive", "negative")
                or route == "passenger_cancel" and outcome in ("otherwise", "preview_required")
                or route == "cancellation_charge_review" and outcome in ("missing_quote", "quoted_fee", "review_material"))
    return (route == "after_cancellation_followup" and outcome in
            ("evidence", "hold", "recorded", "otherwise", "outside", "still_active")
            or route == "cancellation_charge_review" and outcome in
            ("ledger_conflict", "refund_pending", "receipt_gap", "review_material"))


def decide(facts, emotion, history):
    intent = facts.get("intent", "other")
    phase = facts.get("phase", "unknown")
    turn = facts.get("turn", "ask")
    passenger, driver = "passenger_cancel", "driver_cancel"
    quote, bill, review = "cancellation_fee_preview", "after_cancellation_followup", "cancellation_charge_review"
    if intent not in (passenger, driver, quote, bill):
        return "other", "本轮未识别到订单取消业务。", "简短澄清希望处理哪件事。"
    if turn == "withdraw":
        return "other", "用户本轮明确要求保留订单。", "回应已经理解保留订单的意愿，本轮到此结束。"
    if intent == driver:
        return driver, "本轮是司机侧的履约或操作问题。", "确认司机端订单状态和实际可选原因。"
    if intent == passenger and (turn == "act" or phase == "in_trip"):
        return passenger, "本轮提出乘客侧操作，进入原订单状态与确认核对。", "沿用原文核对同单、同价的前次预览和本轮明确确认。"

    last = history[-1] if history else {}
    if intent == passenger and turn in ("retry", "dispute", "manual"):
        if _cancel_attempt(last, quote):
            intent = quote
        elif _cancel_attempt(last, bill):
            intent = bill
    if intent == passenger:
        return passenger, "用户要查看乘客侧取消路径。", "根据该笔订单的实际状态提示下一步。"
    if phase == "cancelled":
        intent = bill
    elif phase in ("before", "in_trip"):
        intent = quote

    # 费用复核只数相邻且阶段一致的实际办理记录。取消后的账单有独立的核对过程。
    attempts = 0
    for row in reversed(history):
        if not _cancel_attempt(row, intent):
            break
        attempts += 1
    unresolved = turn in ("retry", "dispute")
    distressed = (emotion.get("label") in ("angry", "frustrated", "anxious")
                  and emotion.get("intensity") == "high")
    if turn == "manual" or unresolved and (attempts >= 2 or attempts and distressed):
        if turn == "manual":
            why = "用户明确要求复核这笔费用。"
        elif attempts >= 2:
            why = "同一阶段已连续核对至少两次，用户仍然无法解决。"
        else:
            why = "同一笔费用核对后仍有异议，本轮表现出强烈焦急或不满。"
        if intent == quote:
            return review, why + "转提交前的费用复核。", "沿用已查过的预览和用户看到的差异，经原订单渠道核实报价，暂不确认取消。"
        return review, why + "转取消后的款项复核。", "区分订单记录与支付记录，整理同单材料，引导原渠道核实；不承诺退款状态或到款时间。"
    if intent == bill:
        return bill, "用户问的是取消后的账单或退款。", "按当前订单分别核对订单侧、支付侧记录，出现新证据时重新比对。"
    return quote, "用户要核对提交取消前的价格或提示。", "围绕本次取消页报价说明，保留用户决定是否继续的机会。"


CASES = [
    ("一次没有显示，平静续问", {"intent": "cancellation_fee_preview", "phase": "before", "turn": "retry"},
     {"label": "neutral", "intensity": "low"}, [{"route": "cancellation_fee_preview", "outcome": "positive"}], "cancellation_fee_preview"),
    ("同样的续问，强烈焦急", {"intent": "cancellation_fee_preview", "phase": "before", "turn": "retry"},
     {"label": "anxious", "intensity": "high"}, [{"route": "cancellation_fee_preview", "outcome": "positive"}], "cancellation_charge_review"),
    ("尚未核对的报价，即使着急也先预览", {"intent": "cancellation_fee_preview", "phase": "before", "turn": "retry"},
     {"label": "anxious", "intensity": "high"}, [], "cancellation_fee_preview"),
    ("两次核对仍有差异", {"intent": "after_cancellation_followup", "phase": "cancelled", "turn": "dispute"},
     {"label": "neutral", "intensity": "low"}, [{"route": "after_cancellation_followup", "outcome": "evidence"}] * 2, "cancellation_charge_review"),
    ("补到支付状态，按新证据重新查", {"intent": "after_cancellation_followup", "phase": "cancelled", "turn": "provide"},
     {"label": "angry", "intensity": "high"}, [{"route": "after_cancellation_followup", "outcome": "hold"}] * 2, "after_cancellation_followup"),
    ("先前的报价没有证明新退款问题已经核对", {"intent": "after_cancellation_followup", "phase": "cancelled", "turn": "retry"},
     {"label": "frustrated", "intensity": "high"}, [{"route": "cancellation_fee_preview", "outcome": "negative"}], "after_cancellation_followup"),
    ("明确要人工核对当次报价", {"intent": "cancellation_fee_preview", "phase": "before", "turn": "manual"}, {}, [], "cancellation_charge_review"),
    ("明确办理回原确认流程", {"intent": "passenger_cancel", "phase": "before", "turn": "act"},
     {"label": "angry", "intensity": "high"}, [{"route": "passenger_cancel", "outcome": "preview_required"}], "passenger_cancel"),
    ("仅撤回本次取消意愿", {"intent": "passenger_cancel", "turn": "withdraw"}, {},
     [{"route": "passenger_cancel", "outcome": "preview_required"}], "other"),
    ("司机原因选项缺失", {"intent": "driver_cancel", "turn": "retry"}, {"label": "angry", "intensity": "high"}, [], "driver_cancel"),
    ("无关话题不触发订单操作", {"intent": "other", "turn": "act"}, {}, [], "other"),
]

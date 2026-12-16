"""分公司查询的诉求提取和网点复核条件。"""

DISTRICT = "branch_by_district"
LOCATION = "branch_location_missing"
SERVICE = "branch_service_hours"
DIRECTORY = "branch_not_listed_or_contact"
REVIEW = "branch_directory_review"

GUIDE = (
    "依据系统改写后的本轮诉求判断用户现在要办什么。用本轮原话区分用户刚补报的事实、"
    "已经发生的经历和对出行的担心。沿用用户已确认的城市、区县或网点来解释“那里”“那家”。"
    "按照用户的主要目的区分查归属、查办理事项或时段、找真实联络渠道和要求复核。"
    "已经知道网点后问“那周六呢”属于服务时段；用户补充“东区”承接上一轮所在城市。"
    "同一问题中补地区、补日期、追问渠道或纠正笔误可沿用上下文；明确改查另一地区、"
    "另一个人的网点或另一件独立业务时切换事项。担心白跑与已经到店发现不受理分别提取。"
    "不要根据情绪、助手猜测或演示目录认定用户所在地区、网点营业、已经到店或存在冲突。"
)

FIELDS = {
    "intent": (
        "取 branch_by_district（想确认归属且城市区县齐全）、branch_location_missing"
        "（想确认归属但城市或区县不全或有歧义）、branch_service_hours（重点问已知网点的事项、"
        "时段、预约或跨区办理）、branch_not_listed_or_contact（已报未覆盖地区或索要真实电话、"
        "门牌和导航）、branch_directory_review（明确要求人工核实相互矛盾的资料或到店落空的原因）、"
        "other（与查询分公司无关）。普通的“帮我查查”按其业务目的归类。"
    ),
    "relation": (
        "只填 same、new、unknown。承接上文问同一家、同一件事、补齐或纠正刚报的地区为 same；"
        "明确改查另一个网点辖区、换城市、另一件独立事项为 new；首轮或没有足够指向为 unknown。"
    ),
    "area": (
        "取 covered（已明确演示澄湾市及其东区或西区，或已点名其分公司）、incomplete（缺城市或区县）、"
        "ambiguous（多个候选未确定）、outside（城市明确在外地或已知的区县未收录）、unknown。"
        "东城片区、西城片区是已明确澄湾市时相应区的别名。"
    ),
    "update": (
        "仅选本轮最重要的一项。visit_failed 表示用户亲自到店后遇到关门、搬迁、拒办；"
        "records_conflict 表示用户指出两个具体来源或实际答复互相矛盾；asks_review 表示明确要求人工"
        "或原平台复核网点信息。supplied 表示刚补齐或更正城市、区县、网点、办理事项或日期；"
        "still_blocked 表示同一问题按先前路径仍办不了、同一问题一直没答复或仍无法确定区县；"
        "none 表示普通询问或单纯担心。担心白跑、单问今天是否营业、假设现场关门都填 none。"
    ),
}

# 对应源子流程的实际出口。只有与本轮目的相关的出口才参与重复受阻判断。
AREA_GAPS = {"city_unknown", "district_unknown", "town_ambiguous"}
BLOCKERS = {
    LOCATION: AREA_GAPS,
    DISTRICT: AREA_GAPS,
    SERVICE: {"service_exception", "service_not_listed", "service_missing"} | AREA_GAPS,
    DIRECTORY: {"outside_coverage", "contact_unavailable"},
}

NORMAL = {
    DISTRICT: ("城市和辖区已明确，当前询问分公司归属。", "沿用用户给出的城市和区县，返回对应的演示归属。"),
    LOCATION: ("查归属还缺一项定位依据。", "保留已经确认的地点，只问能区分候选网点的那一项。"),
    SERVICE: ("当前要核对指定网点的办理事项或时段。", "区分常规时段、特殊日期和具体业务的受理范围。"),
    DIRECTORY: ("本轮需要查目录覆盖范围或真实联络渠道。", "说明演示目录的覆盖范围，引导从原平台当前网点目录核实。"),
}

EXTRA = [{
    "intent": REVIEW,
    "name": "查询分公司 · 网点信息复核",
    "description": "到店未办成、网点信息相互矛盾，或同一地点和事项多轮仍无法确认时，整理给原平台核实的问题。",
    "branches": [
        ("city_unknown", "verify_city", "核对服务城市", "沿用用户已经报过的区县或片区，让用户从原平台服务城市页核对城市名称，再向客服核实该片区的归属。"),
        ("district_unknown", "verify_area", "核对辖区划分", "用户已报城市。保留片区或街道简称，从原平台网点目录核对其所属辖区；需要人工时可直接询问该片区由哪家受理。"),
        ("town_ambiguous", "verify_boundary", "核对交界处归属", "把仍有歧义的两个辖区和要办的事项一起交原平台确认，可用片区或街道名说明交界位置。"),
        ("service_exception", "verify_opening", "核对指定日期与预约", "常规时段已经解释过。带上已知网点、计划到访日期和事项，通过原平台当天公告或人工服务确认开放时段和是否须预约。"),
        ("service_not_listed", "verify_service", "核对具体受理柜台", "地区归属已经查过。用网点名称和用户要办的事项询问原平台该点能否受理、若要另约应该到哪一处。"),
        ("contact_unavailable", "verify_contact", "核对官方联络入口", "优先使用原平台应用内网点详情或在线客服，请其确认最新联络方式及具体入口，再安排行程。"),
        ("outside_coverage", "verify_coverage", "查询目录以外的负责网点", "沿用已给的城市和辖区，让原平台客服按该地区和办理事项核实实际负责网点。"),
        ("*", "compare_records", "整理网点复核问题", "汇总已知网点、办理事项和用户遇到的差异。将目录提示与现场或另一来源的说法分别列明，请原平台正式渠道核对实际地点、受理范围或开放安排。"),
    ],
}]


def decide(facts, emotion, history):
    intent = facts.get("intent", "other")
    if intent not in NORMAL and intent != REVIEW:
        return "other", "本轮诉求未指向分公司查询。", "请用户说明与网点有关的具体问题。"

    update = facts.get("update", "none")
    if update == "visit_failed":
        return REVIEW, "用户明确报告到店后未能办理。", "先回应这次到店的经历，按用户原话列出受阻点，请原平台确认下一次到访安排。"
    if update == "records_conflict":
        return REVIEW, "用户指出具体来源对同一网点的信息有冲突。", "列出相互矛盾的两项信息，请原平台核实最新生效的一项。"
    if update == "asks_review" or intent == REVIEW:
        return REVIEW, "用户本轮明确要求复核网点信息。", "归纳要核实的网点和事项，说明用户可向原平台核实的入口。"

    area = facts.get("area", "unknown")
    if intent in (LOCATION, DISTRICT):
        if area == "covered":
            intent = DISTRICT
        elif area == "outside":
            intent = DIRECTORY
        elif area in ("incomplete", "ambiguous"):
            intent = LOCATION
    reason, guidance = NORMAL[intent]
    if update == "supplied":
        return intent, "用户补充或更正了决定本轮查询的资料。" + reason, guidance

    if facts.get("relation") != "same" or not history or update != "still_blocked":
        return intent, reason, guidance

    last = history[-1]
    if last.get("route") == REVIEW:
        return REVIEW, "同一核实事项经上轮整理后仍未解决。", "接着询问原平台最新回应或尚有出入的一个字段，以便继续核对。"
    blocker = last.get("outcome")
    if last.get("route") not in NORMAL or blocker not in BLOCKERS[intent]:
        return intent, reason, guidance

    distressed = emotion.get("intensity") == "high" and emotion.get("label") in {"angry", "frustrated", "anxious"}
    if distressed:
        return REVIEW, "上轮查询停在同一阻碍，本轮仍未解决且用户明确表达强烈压力。", "先回应用户已经花费的时间，直接给出需复核的问题与官方渠道。"
    if len(history) >= 2 and history[-2].get("route") in NORMAL and history[-2].get("outcome") == blocker:
        return REVIEW, "此前两轮都停在相同的实际出口，用户仍然受阻。", "沿用两轮已经给出的资料，整理一次可交原平台核实的问题。"
    return intent, "上轮留下一个待确认字段，本轮继续办理同一事项。", guidance


def example(name, intent, area, update, feeling, steps, expected, relation="same"):
    facts = {"intent": intent, "area": area, "relation": relation, "update": update}
    emotion = {"label": feeling[0], "intensity": feeling[1]}
    history = [{"route": route, "outcome": outcome, "detail": ""} for route, outcome in steps]
    return name, facts, emotion, history, expected


CASES = [
    example("首次着急也先补地区", LOCATION, "incomplete", "none", ("anxious", "high"), [], LOCATION),
    example("平静地继续澄清一次", LOCATION, "incomplete", "still_blocked", ("neutral", "low"),
            [(LOCATION, "district_unknown")], LOCATION),
    example("同一阻碍伴随强烈受挫转复核", LOCATION, "incomplete", "still_blocked", ("frustrated", "high"),
            [(LOCATION, "district_unknown")], REVIEW),
    example("缺乏实际受阻记录时保持正常查询", LOCATION, "incomplete", "still_blocked", ("frustrated", "high"),
            [], LOCATION),
    example("回复猜测或其他出口不能替代真实阻碍", LOCATION, "incomplete", "still_blocked", ("angry", "high"),
            [(DISTRICT, "branch_resolved")], LOCATION),
    example("相同未决辖区连续两次转复核", LOCATION, "ambiguous", "still_blocked", ("neutral", "low"),
            [(DISTRICT, "town_ambiguous"), (LOCATION, "town_ambiguous")], REVIEW),
    example("从缺城市到缺区县已经取得进展", LOCATION, "incomplete", "still_blocked", ("neutral", "low"),
            [(LOCATION, "city_unknown"), (LOCATION, "district_unknown")], LOCATION),
    example("强烈情绪下新补的东区仍先查归属", LOCATION, "covered", "supplied", ("angry", "high"),
            [(LOCATION, "district_unknown")], DISTRICT),
    example("补齐后发现未覆盖直接查正式渠道", LOCATION, "outside", "supplied", ("frustrated", "high"),
            [(LOCATION, "district_unknown")], DIRECTORY),
    example("已知网点问周六且担心白跑", SERVICE, "covered", "none", ("anxious", "high"),
            [(DISTRICT, "branch_resolved")], SERVICE),
    example("指定日期已解释仍受阻且焦急", SERVICE, "covered", "still_blocked", ("anxious", "high"),
            [(SERVICE, "service_exception")], REVIEW),
    example("电话没找到不会沿用旧辖区澄清", DIRECTORY, "covered", "still_blocked", ("angry", "high"),
            [(LOCATION, "district_unknown")], DIRECTORY),
    example("实际到店而拒办", SERVICE, "covered", "visit_failed", ("neutral", "low"), [], REVIEW),
    example("两个有效来源说法冲突", DISTRICT, "covered", "records_conflict", ("neutral", "low"), [], REVIEW),
    example("换城市后旧受阻不触发复核", LOCATION, "incomplete", "still_blocked", ("angry", "high"),
            [(LOCATION, "district_unknown")], LOCATION, relation="new"),
    example("不相关问题走兜底", "other", "unknown", "none", ("angry", "high"),
            [(SERVICE, "service_exception")], "other"),
]

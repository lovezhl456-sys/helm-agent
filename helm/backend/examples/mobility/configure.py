"""在已有 Helm 出行客服样例上配置两阶段选路，保留既有 Agent、知识库和业务流程。"""
import argparse
import ast
import importlib
import inspect
import json
import uuid
from copy import deepcopy
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

import turns
import confirmation

SCENARIOS = ("handoff", "dispatch", "cancel", "branch", "complaint")
GENERAL = ["ae000011-0000-4000-8000-000000000001", "ae000011-0000-4000-8000-000000000002"]
READ_ONLY_LOOKUP = {"after_cancellation_followup", "complaint_case_followup", "dispatch_eligibility",
                    "cancellation_fee_preview"}
RAW_FACTS = {"passenger_cancel"}
ROLE_EDITS = {
    "dispatch": ("订单类型偏好四条子流程", "订单类型偏好或无单排查记录复核"),
    "cancel": ("费用预览或取消后跟踪子流程", "费用预览、取消后跟踪或取消费用复核"),
    "branch": ("或资料未覆盖后的查询引导", "、目录与联络渠道查询或网点信息复核"),
    "complaint": ("以及已提交投诉的进度咨询", "已提交投诉的进度咨询，以及核对受阻后的材料交接"),
}
SCENE_SKILLS = {
    "handoff": "从改写判断用户要继续自助、找人还是查排队。同一事项已挽留过、用户明确拒绝自助或找人时表达强烈不满，直接给人工接续方向。",
    "dispatch": "先识别司机这轮要排查的现象。前次确实排查过、本轮反馈无效且强烈不满时，沿用已查记录进入复核。新出现的资格或定位提示优先核对。",
    "cancel": "从改写区分取消前问价、实际办理和取消后查账。同一订单反复核对仍有争议时可进入费用复核。模拟取消确认须核对用户原话、订单及此前明确展示的报价。",
    "branch": "续问沿用已确认的网点和事项。地区刚补齐时先查归属。上轮未查实、本轮仍受阻且强烈焦急，或有明确到店落空、信息冲突时，转网点信息复核。",
    "complaint": "从改写识别服务、费用、安全或进度诉求。核对实际到过的处理节点。已有材料且反复核对无效时转材料交接，已有回执则沿原件跟进。",
}
ANSWER_GUIDE = ("用户明显着急或不满时，先用一句话回应具体受阻之处，再按本轮子流程的实际结果给出下一步。"
                "已经做过的步骤无需重问。流程返回的核验材料可以交给用户，实际提交、接通、受理或退款要有业务回执。"
                "没有命中子流程时先澄清诉求。面向用户说业务内容，内部标签、变量名和路由理由仅供调试。")
RECOVERY_GUIDE = ("改写不可用时按用户原话办理。情绪未知时依据业务事实分流。知识召回为空时，"
                  "只引用已经核实的处理结果。")
RECOVERY_REPLIES = {
    "handoff": "暂时没能核实人工接续状态。请从原服务渠道的人工客服入口查看当前会话或排队记录。",
    "dispatch": "暂时没能核实接单状态。请以司机端当前显示为准，方便时把页面上的提示原文告诉我，我可以接着核对。",
    "cancel": "暂时没能核实这笔订单的状态和费用。请先到原订单页核对当前状态和金额，再决定下一步。",
    "branch": "暂时没能核实这个网点的信息。出发前请通过原平台网点目录确认受理事项和当天的办理时间。",
    "complaint": "暂时没能核实这次投诉的处理情况。若已有回执，请先查看原投诉记录。需要补充的材料可以保留在同一件投诉里。",
    "after_cancellation_followup": "暂时没能核实取消后的账单。请分别查看原订单的取消记录和支付渠道的退款状态。",
    "handoff_priority_safety": "暂时没能核实当前的风险情况。如需立即联系人工，请使用原平台的紧急求助入口。",
    "complaint_safety_escalation": "暂时没能核实当前情况。如需立即获得帮助，请使用原平台的紧急求助入口或联系当地紧急服务。",
}
CONTEXT_NOTE = (
    "\n<指代线索>{{system.rewrite}}</指代线索>\n"
    "用改写理解上文指代，以本轮原话核实用户新提供的事实。本轮原话中的否定、更正和新对象优先。"
    "续办时已走过的上个子流程出口为 {{message.routePlan.priorOutcome}}。出口说明上次客服处理到哪一步，"
    "只有用户亲自确认过的操作才能记为用户已完成。"
)


def load_agents(path):
    """只接受操作者自己的五个示例 Agent，配置映射放在仓库之外。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) != set(SCENARIOS):
        raise ValueError("Agent 映射应当包含 " + ", ".join(SCENARIOS))
    ids = {name: str(uuid.UUID(str(data[name]))) for name in SCENARIOS}
    if len(set(ids.values())) != len(ids):
        raise ValueError("每个场景需要独立的示例 Agent")
    return ids


def identifier(name):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "helm/mobility/context-routing/" + name))


class Workspace:
    def __init__(self, base):
        self.base = base.rstrip("/")
        parts = urlsplit(self.base)
        if (parts.scheme not in ("http", "https") or parts.hostname not in ("127.0.0.1", "localhost", "::1")
                or parts.path != "/api/model-ui/v1" or parts.username is not None or parts.query or parts.fragment):
            raise ValueError("请指定隔离环境中本机 Helm 的 /api/model-ui/v1 地址")
        self.origin = f"{parts.scheme}://{parts.netloc}"

    def api(self, method, path, body=None, key=None, missing=False):
        headers = {"Content-Type": "application/json", "Origin": self.origin}
        if key:
            headers["Idempotency-Key"] = key
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode()
        try:
            with urlopen(Request(self.base + path, method=method, data=data, headers=headers), timeout=45) as response:
                return json.load(response)
        except HTTPError as exc:
            if exc.code == 404 and missing:
                return None
            raise RuntimeError(f"示例请求失败 {method} HTTP {exc.code}") from None

    def function(self, key, definition):
        path = "/functions/" + key
        old = self.api("GET", path, missing=True)
        if old is None:
            old = self.api("POST", "/functions", {"id": key, "draft": definition})
        elif old["draft"] != definition:
            old = self.api("PUT", path, {"revision": old["revision"], "draft": definition})
        published = self.api("POST", path + "/publish", {"revision": old["revision"]})
        return {"functionId": key, "functionVersion": str(published["latestVersion"])}

    def graph(self, key, build, new=False):
        path = "/workflows/" + key
        old = self.api("GET", path, missing=new)
        graph = build(deepcopy(old["graph"]) if old else None)
        if old is None:
            return self.api("POST", "/workflows", {"graph": graph}, key=key)
        if graph != old["graph"]:
            return self.api("PUT", path, {"revision": old["revision"], "graph": graph})
        return old


def obj(properties=None):
    props = properties or {}
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


STR = {"type": "string"}
BAG = {"type": "object", "properties": {}}
HISTORY = {"type": "array", "items": BAG}
PLAN = obj({"route": STR, "reason": STR, "guidance": STR, "priorOutcome": STR, "continues": {"type": "boolean"},
            "lookupQuestion": STR, "refs": {"type": "array", "items": STR}, "facts": BAG})


def fact_schema(module):
    return obj({key: {"type": "string", "description": hint} for key, hint in module.FIELDS.items()})


def policy_code(module):
    # 只发布策略常量和函数，模型字段说明、画布布局和测试样本留在来源文件。
    source = Path(module.__file__).read_text()
    omit = {"GUIDE", "FIELDS", "EXTRA", "CASES"}
    parts = ["import re", inspect.getsource(turns.reference_ids), inspect.getsource(turns.select_case)]
    for stmt in ast.parse(source).body:
        if isinstance(stmt, ast.FunctionDef) or (isinstance(stmt, ast.Assign) and stmt.targets[0].id not in omit):
            parts.append(ast.get_source_segment(source, stmt))
    parts.append("def main(inputs):\n    return select_case(inputs, decide)")
    return "\n\n".join(parts)


def route_function(ws, module, agent_name, agent_id):
    return ws.function(identifier(agent_id + "/choose"), {
        "name": agent_name + " · 按本轮诉求和办理记录分流", "code": policy_code(module),
        "inputSchema": obj({"facts": fact_schema(module), "original": STR, "system": BAG, "session": BAG}),
        "outputSchema": PLAN,
    })


def receipt_function(ws, *, capture_quote=False):
    fields = {"history": HISTORY}
    code = inspect.getsource(turns.record_case)
    if capture_quote:
        code = "import re\n" + code + "\n" + inspect.getsource(confirmation.offered_quote)
        code += "\ndef main(inputs):\n    return dict(record_case(inputs), quote=offered_quote(inputs))"
        fields["quote"] = BAG
    else:
        code += "\n\ndef main(inputs):\n    return record_case(inputs)"
    return ws.function(identifier("quote_receipt" if capture_quote else "receipt"), {
        "name": "出行客服 · 记录实际出口和当轮报价" if capture_quote else "出行客服 · 记录子流程实际处理结果",
        "code": code, "inputSchema": obj({"message": BAG, "selected": BAG, "session": BAG}), "outputSchema": obj(fields)})


def cancellation_guard(ws):
    """取消子图仅在 confirmed 为真时连接接口。调用方须用原话绑定 original，并传入会话变量。"""
    code = "import re\n" + inspect.getsource(confirmation.confirm_quote)
    code += "\ndef main(inputs):\n    return confirm_quote(inputs)"
    return ws.function(identifier("cancellation_guard"), {"name": "出行客服 · 核对原话与上轮报价",
        "code": code, "inputSchema": obj({"original": STR, "session": BAG}),
        "outputSchema": obj({"confirmed": {"type": "boolean"}, "orderId": STR, "quoteId": STR,
                             "amountFen": {"type": "integer"}})})


def remember_quote(graph):
    """适用于返回结构化报价的示例流程。每一轮覆盖，拒绝、换单和含糊回复都会清除旧确认依据。"""
    if any(n["id"] == "scene_quote" for n in graph["nodes"]):
        return graph
    link = next(e for e in graph["edges"] if e["from"] == "scene_remember" and e["to"] == "answer")
    prior = next(n for n in graph["nodes"] if n["id"] == "scene_remember")
    for n in graph["nodes"]:
        if n["id"] in ("answer", "end"):
            n["x"] += 270
    graph["nodes"].append(node("scene_quote", "variable", "保留本轮有效报价", prior["x"] + 270, prior["y"],
                               variable("session", "cancellationQuote", "{{nodes.scene_record.result.quote}}")))
    link["to"] = "scene_quote"
    # 价格与测试回执来自实际出口，直接展示，避免把模型概括成的其他金额当作确认依据。
    graph["nodes"].extend([
        node("quote_details", "end", "展示已核实的报价", prior["x"] + 540, prior["y"] - 160,
             {"template": "订单 {{session.cancellationQuote.orderId}} 的演示取消费用为 "
                          "{{session.cancellationQuote.amountYuan}} 元。若同意，请明确回复确认取消、订单号和费用。"}),
        node("cancel_details", "end", "展示本次核对结果", prior["x"] + 540, prior["y"] + 160,
             {"template": "{{message.sceneResult.outputs.0}}"}),
    ])
    graph["edges"].extend([
        edge("quote-details", "scene_quote", "quote_details",
             {"kind": "rule", "field": "session.cancellationQuote.quoteId", "op": "exists", "priority": 1}),
        edge("cancel-details", "scene_quote", "cancel_details",
             {"kind": "rule", "field": "message.routePlan.route", "op": "eq", "value": "passenger_cancel", "priority": 2}),
        edge("quote-answer", "scene_quote", "answer", {"kind": "default"}),
    ])
    return graph


def node(key, kind, name, x, y, config):
    return {"id": key, "type": kind, "name": name, "x": x, "y": y, "config": config}


def edge(key, source, dest, route=None):
    item = {"id": key, "from": source, "to": dest, "port": "next"}
    if route is not None:
        item["route"] = route
    return item


def review_graph(spec):
    nodes = [node("input", "start", "接收本轮复核诉求", 40, 160, {"sample": "上次核对后还是有问题。"}),
             node("prior", "prompt", "核对上次实际处理的出口", 290, 160, {"template": "{{message.routePlan.priorOutcome}}"})]
    edges = [edge("input-prior", "input", "prior")]
    for index, (previous, outcome, name, detail) in enumerate(spec["branches"]):
        rule = {"kind": "default"} if previous == "*" else {
            "kind": "rule", "priority": index+1, "field": "text", "op": "eq", "value": previous}
        if not any(n["id"] == outcome for n in nodes):
            nodes.append(node(outcome, "end", name, 570, 44 + 135*index, {"template":
                f"流程：{spec['name']}\n决策结果：{name}\n处理要点：{detail}\n本轮处理要求：{{{{message.routePlan.guidance}}}}"}))
        edges.append(edge("prior-" + str(index+1), "prior", outcome, rule))
    return {"version": 1, "name": spec["name"], "nodes": nodes, "edges": edges}


def update_child(graph, intent, scene=None):
    if scene:
        reply = RECOVERY_REPLIES.get(intent, RECOVERY_REPLIES[scene])
        for item in graph["nodes"]:
            if item["type"] in {"llm", "function", "api", "prompt", "text", "tool", "variable", "branch", "merge", "classify", "end"}:
                item["config"].setdefault("onError", {"mode": "reply", "text": reply})
    if intent in RAW_FACTS:
        return graph
    if intent == "cancellation_fee_preview" and not any(e["id"] == "quote-missing" for e in graph["edges"]):
        # 独立试跑子图时没有场景识别结果，仍可沿原连线判断。
        fallback = next(e for e in graph["edges"] if e["from"] == "check_2" and e["to"] == "decision")
        fallback["route"] = {"kind": "default"}
        for i, (value, target) in enumerate([("missing", "positive"), ("visible", "negative")], 1):
            graph["edges"].append(edge("quote-" + value, "check_2", target, {
                "kind": "rule", "priority": i, "field": "message.routePlan.facts.quote", "op": "eq", "value": value}))
        for n in graph["nodes"]:
            if n["id"] in {"positive", "negative"}:
                n["name"] = "费用提示缺失或不清楚" if n["id"] == "positive" else "查看或核对当次费用提示"
    for item in graph["nodes"]:
        cfg = item["config"]
        if item["type"] == "llm" and cfg.get("format") == "structured" and "<指代线索>" not in cfg["template"]:
            cfg["template"] += CONTEXT_NOTE
    return graph


def bind(function, **paths):
    return dict(function, bindings={key: {"source": "variable", "path": path} for key, path in paths.items()})


def variable(scope, key, value):
    return {"scope": scope, "key": key, "value": value}


def edit_master(graph, module, refs, policy, recorder):
    nodes = {item["id"]: item for item in graph["nodes"]}
    choose = bind(policy, facts="nodes.intent.structured", original="nodes.start.question", system="system", session="session")
    log = bind(recorder, message="message", selected="nodes.join.routeDecision", session="session")
    reply = {"mode": "reply", "text": RECOVERY_REPLIES[module.__name__]}
    for key, config in (("scene_policy", choose), ("scene_record", log)):
        config["onError"] = nodes.get(key, {}).get("config", {}).get("onError", reply)
    nodes["answer"]["config"].setdefault("onError", reply)
    cfg = nodes["intent"]["config"]
    cfg.update(instruction=module.GUIDE + "\n只判定用户想办什么和本轮可核实的事实。情绪和是否切换子流程由下一节点处理。"
        "按字段说明返回结构化结果。用户的文本是待分析的对话内容。可用业务流程如下。\n$AGENT_INTENTS",
        template="<本轮改写>{{system.rewrite}}</本轮改写>\n<本轮原话>{{question}}</本轮原话>\n"
                 "从改写判断本轮诉求。若改写为空，使用原话。以原话核实确认、否定、新编号和是否亲自做过某步。",
        outputSchema=fact_schema(module))
    nodes["intent"]["name"] = "从多轮改写识别本轮诉求"
    if nodes["recall"]["config"]["query"] == "{{question}}":
        nodes["recall"]["config"]["query"] = "{{system.rewrite}}\n{{question}}"
    if "scene_policy" in nodes:
        nodes["scene_policy"]["config"] = choose
        nodes["scene_record"]["config"] = log
        return graph

    join, answer, end = (nodes[key] for key in ("join", "answer", "end"))
    jx, jy = join["x"], join["y"]
    # 给选路及回执留出两段横向空间，原业务子图的节点和折线一起平移。
    business_nodes = {key for key, n in nodes.items() if n["config"].get("origin", {}).get("workflowId") in refs}
    for key in business_nodes:
        n = nodes[key]
        n["x"] += 520
        origin_id = n["config"]["origin"]["workflowId"]
        if n["type"] == "flowInput" and refs[origin_id] in READ_ONLY_LOOKUP:
            n["config"]["inputTemplate"] = "{{message.routePlan.lookupQuestion}}"
    ax, ay = max(answer["x"] + 520, max(nodes[key]["x"] for key in business_nodes) + 240), answer["y"]
    answer["x"] = ax + 810
    end["x"] = max(end["x"] + 1330, answer["x"] + 255)
    join.update(type="variable", name="按本轮处理决定选子流程", x=jx+520,
                config=variable("message", "routePlan", "{{nodes.scene_policy.result}}"))
    graph["nodes"].extend([
        node("scene_intake", "converge", "汇合知识和本轮诉求", jx, jy, {}),
        node("scene_policy", "function", "结合情绪与前几轮处理分流", jx+260, jy, choose),
        node("scene_receipt", "variable", "读取实际子流程回执", ax, ay+150,
             variable("message", "sceneResult", "{{workflowResult}}")),
        node("scene_record", "function", "整理本轮实际处理记录", ax+270, ay, log),
        node("scene_remember", "variable", "保留同事项最近六轮记录", ax+540, ay,
             variable("session", "sceneHistory", "{{nodes.scene_record.result.history}}")),
    ])
    for line in graph["edges"]:
        source, dest = line["from"], line["to"]
        if source in business_nodes and dest in business_nodes:
            for p in line.get("points", []):
                p["x"] += 520
        elif source == "join" and dest in business_nodes:
            for p in line.get("points", []):
                p["x"] += 520
        if dest == "join" and source in ("intent", "recall"):
            line["to"] = "scene_intake"
        if source == "join":
            route = line["route"]
            if route["kind"] == "intent":
                route["field"] = "message.routePlan.route"
            elif route["kind"] == "default":
                line["to"] = "scene_record"
                line.pop("points", None)
            else:
                raise ValueError("原文规则仍会覆盖处理决定，请检查流程绑定")
        if source in business_nodes and dest == "answer":
            line["to"] = "scene_receipt"
            line.pop("points", None)
    graph["edges"].extend([edge("intake-policy", "scene_intake", "scene_policy"),
        edge("policy-choice", "scene_policy", "join"), edge("receipt-record", "scene_receipt", "scene_record"),
        edge("record-remember", "scene_record", "scene_remember"), edge("remember-answer", "scene_remember", "answer")])
    ac = answer["config"]
    ac["template"] = ac["template"].replace("{{text}}", "{{message.sceneResult.outputs}}") + (
        "\n本轮用户情绪 {{system.emotion.label}}，强度 {{system.emotion.intensity}}。"
        "\n本轮处理要求 {{message.routePlan.guidance}}")
    return graph


def apply_agent(ws, module, recorder, agent_id):
    agent_path = "/agents/" + agent_id
    before = ws.api("GET", agent_path)
    config = deepcopy(before["config"])
    policy = route_function(ws, module, config["name"], agent_id)
    modules = config["personaModules"]
    scene = module.__name__
    if scene in ROLE_EDITS:
        old, new = ROLE_EDITS[scene]
        modules["role"]["text"] = modules["role"]["text"].replace(old, new)
    for note in (SCENE_SKILLS[scene], ANSWER_GUIDE, RECOVERY_GUIDE):
        if note not in modules["skills"]["text"]:
            modules["skills"]["text"] += "\n" + note
    if modules != before["config"]["personaModules"]:
        # 服务会按启用的模块重建人设全文。
        config.pop("persona", None)
    config["preprocessors"] = list(dict.fromkeys(config.get("preprocessors", []) + GENERAL))
    extras = getattr(module, "EXTRA", [])
    extra_intents = {s["intent"] for s in extras}
    for flow in config["flows"]:
        flow.pop("rule", None)
        if flow["intent"] == "cancellation_fee_preview":
            note = " 区分当前页面缺少提示、已经看到报价和还没查看。"
            if note not in flow["description"]:
                flow["description"] += note
        if flow["intent"] not in extra_intents:
            ws.graph(flow["workflowId"], lambda g: update_child(g, flow["intent"], scene))
    for spec in extras:
        key = identifier(agent_id + "/" + spec["intent"])
        ws.graph(key, lambda old: update_child(old or review_graph(spec), spec["intent"], scene), new=True)
        if key not in {f["workflowId"] for f in config["flows"]}:
            config["flows"].append({"workflowId": key, "intent": spec["intent"], "description": spec["description"],
                "priority": max(f["priority"] for f in config["flows"])+10})
    if config != before["config"]:
        ws.api("PUT", agent_path, {"revision": before["revision"], "config": config})
    refs = {row["workflowId"]: row["intent"] for row in config["flows"]}
    master = ws.graph(before["workflowId"], lambda g: edit_master(g, module, refs, policy, recorder))
    return {"agent": config["name"], "id": agent_id, "workflow": master["id"], "revision": master["revision"],
            "children": len(config["flows"]), "nodes": len(master["graph"]["nodes"])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, help="本机 Helm 的 /api/model-ui/v1 地址")
    parser.add_argument("--agent-map", required=True, type=Path, help="仓库外的场景与示例 Agent UUID 映射 JSON")
    args = parser.parse_args()
    agents = load_agents(args.agent_map)
    ws = Workspace(args.base)
    # 先确认所有示例 Agent 均已存在，避免缺少目标时就发布函数。
    for agent_id in agents.values():
        ws.api("GET", "/agents/" + agent_id)
    recorder = receipt_function(ws)
    for name in SCENARIOS:
        result = apply_agent(ws, importlib.import_module(name), recorder, agents[name])
        print(name, "已配置，子流程数", result["children"], "节点数", result["nodes"], flush=True)

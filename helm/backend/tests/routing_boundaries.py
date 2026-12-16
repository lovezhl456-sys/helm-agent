"""013 AC-004、009、010：使用独立数据库、真实 Java 引擎和本地模型替身。"""
import json
import sqlite3
import sys
from contextlib import closing
from copy import deepcopy
from uuid import uuid4

from agent_preprocessors import edge, node
from runtime_support import Mock, Runtime, model_graph


def uid():
    return str(uuid4())


def model_input(properties):
    body = model_graph(format="structured")
    body["graph"]["nodes"][1]["config"]["outputSchema"] = {
        "type": "object", "properties": properties, "required": [],
    }
    return body


def route_to(key, target, **condition):
    return {**edge("p", target), "id": key, "route": condition}


def decision(rt, body, payload, expected, ordered):
    rt.mock.text = json.dumps(payload)
    rid = rt.create(body)
    snap = rt.wait(rid)
    assert snap["run"]["status"] == "succeeded", (snap.get("error"), rt.node(rid, "p")["node"])
    assert [key for key in snap["takenEdges"] if key in ordered] == [expected], snap["takenEdges"]
    evidence = rt.node(rid, "p")["routing"]
    assert evidence["selectedEdgeId"] == expected, evidence
    stop = ordered.index(expected) + 1
    checked = evidence["checked"]
    assert [e["edgeId"] for e in checked] == ordered[:stop], checked
    assert [e["matched"] for e in checked] == [False] * (stop - 1) + [True], checked
    conditions = {e["id"]: e["route"] for e in body["graph"]["edges"] if "route" in e}
    assert evidence["kind"] == conditions[expected]["kind"]
    assert evidence["unchecked"] == [
        {"edgeId": key, "kind": conditions[key]["kind"], **({"priority":conditions[key]["priority"]}
         if "priority" in conditions[key] else {})} for key in ordered[stop:]
    ], evidence["unchecked"]
    return rid, snap, checked


def priority(rt):
    body = model_input({"intent": {"type": "string"}, "tier": {"type": "string"}})
    graph = body["graph"]
    conditions = {
        "r20": dict(kind="rule", priority=20, field="structured.tier", op="eq", value="VIP"),
        "r80": dict(kind="rule", priority=80, field="structured.tier", op="contains", value="V"),
        "i1": dict(kind="intent", priority=1, field="structured.intent", intent="refund"),
        "fallback": dict(kind="default"),
    }
    graph["nodes"].pop()
    graph["edges"].pop()
    for key, condition in conditions.items():
        graph["nodes"].append(node("out_" + key, "end", {"template": key}))
        graph["edges"].append(route_to(key, "out_" + key, **condition))
    for _ in range(2):
        for tier, intent, expected in [
            ("VIP", "refund", "r20"), ("V", "refund", "r80"),
            ("guest", "refund", "i1"), ("guest", "other", "fallback"),
        ]:
            rid, snap, _ = decision(rt, body, {"tier": tier, "intent": intent}, expected, list(conditions))
            assert [o["text"] for o in snap["outputs"]] == [expected], snap["outputs"]
        graph["edges"].reverse()

    # 模拟只有选中记录、没有逐项检查记录的老请求。读详情不能反推哪些条件未命中。
    with closing(sqlite3.connect(rt.dir / "workflows.sqlite3")) as db:
        with db:
            changed = db.execute("""UPDATE run_events
                SET payload_json=json_remove(payload_json,'$.checked','$.unchecked')
                WHERE run_id=? AND kind='route.decided'""", (rid,))
            assert changed.rowcount == 1
    legacy = rt.node(rid, "p")["routing"]
    assert legacy["selectedEdgeId"] == "fallback" and "checked" not in legacy and "unchecked" not in legacy

    graph["edges"][1]["route"]["priority"] = 1
    graph["edges"][2]["route"]["priority"] = 9999
    decision(rt, body, {"tier": "VIP", "intent": "refund"}, "r20", list(conditions))
    for bad in [1, 0, 10000, "missing", "double", "mixed", "unknown"]:
        invalid = deepcopy(body)
        edges = invalid["graph"]["edges"]
        if bad == "missing":
            # 保留原出口，避免因不可达节点提前报错。
            edges[-1]["route"] = dict(kind="rule", priority=50, field="text", op="exists")
        elif bad == "double":
            edges[2]["route"] = {"kind": "default"}
        elif bad == "mixed":
            del edges[2]["route"]
        elif bad == "unknown":
            edges[2]["route"]["field"] = "nodes.notConnected.text"
        else:
            edges[2]["route"]["priority"] = bad
        status, result = rt.submit(invalid)
        error = result.get("error", {})
        assert status == 422 and error.get("code") == "EDGE_ROUTE_INVALID", (bad, status, result)
        source = next(e for e in edges if e["id"] == error["edgeId"])
        assert (source["from"], source["port"]) == ("p", "next")


def compare_branch(rt):
    missing = object()
    for value, op, match, rule_hit, old_hit in [
        (missing, "exists", None, False, False),
        (None, "exists", None, True, False),
        ("", "exists", None, True, False),
        (1, "eq", "1", False, True),
        ("1", "eq", 1, False, True),
        (1, "eq", 1, True, True),
        ("VIP", "eq", "vip", False, True),
        ("vip", "eq", "vip", True, True),
        (None, "eq", None, True, True),
    ]:
        # JSON 输出约束没有 nullable 类型。仅显式 null 走开放对象，缺失用已声明可选字段。
        props = {} if value is None else {"value": {"type": "number" if isinstance(value, int) else "string"}}
        body = model_input(props)
        graph = body["graph"]
        graph["nodes"].pop()
        graph["nodes"].extend([
            node("legacy", "branch", {"field": "nodes.p.structured.value",
                 "operator": "equals" if op == "eq" else "exists", "match": "" if match is None else str(match)}),
            node("yes", "end", {"template": "是"}), node("no", "end", {"template": "否"}),
        ])
        graph["edges"][1:] = [
            route_to("test", "legacy", kind="rule", field="structured.value", priority=1, op=op, value=match),
            route_to("fallback", "legacy", kind="default"),
            edge("legacy", "yes", "yes"), edge("legacy", "no", "no"),
        ]
        payload = {} if value is missing else {"value": value}
        _, snap, checked = decision(rt, body, payload, "test" if rule_hit else "fallback", ["test", "fallback"])
        assert [o["id"] for o in snap["outputs"]] == ["yes" if old_hit else "no"], (value, snap["outputs"])
        first = checked[0]
        assert first["fieldPresent"] is (value is not missing) and ("actual" in first) == (value is not missing), first
        if value is not missing:
            assert type(first["actual"]) is type(value) and first["actual"] == value, first


def expand_limits(rt):
    def call(method, path, body=None, want=200):
        status, data = rt.api(method, path, body, uid())
        assert status == want, (path, status, str(data)[:280])
        return data

    master = call("POST", "/agents/template", {})["graph"]

    def config(total_nodes, total_edges):
        # 单业务槽换为一张子图和一个返回节点，保留槽两端的边，并增加一条返回边。
        count = total_nodes - len(master["nodes"])
        target = total_edges - len(master["edges"]) - 1
        nodes = [node("source", "start")] + [
            node("p" + str(i), "prompt", {"template": "校验"}) for i in range(count - 2)
        ] + [node("out", "end", {"template": "完成"})]
        edges = []
        for gap in range(1, count):
            for i in range(count - gap):
                if len(edges) == target:
                    break
                edges.append(edge(nodes[i]["id"], nodes[i + gap]["id"]))
        assert len(edges) == target and len(nodes) == count
        child = call("POST", "/workflows", {
            "graph": {"version": 1, "name": f"容量 {total_nodes}/{total_edges}", "nodes": nodes, "edges": edges}
        }, 201)
        return {"name": "容量回归", "persona": "核验", "flows": [{"workflowId": child["id"]}]}

    agent = call("POST", "/agents", {"id": uid(), "config": config(128, 512)}, 201)
    path = "/agents/" + agent["id"]
    main_graph = "/workflows/" + agent["workflowId"]
    head = call("GET", main_graph)
    assert (len(head["graph"]["nodes"]), len(head["graph"]["edges"])) == (128, 512)
    releases = "/quality" + path + "/releases"
    summary = call("GET", releases)
    publish = {k: summary[k] for k in ("agentRevision", "workflowRevision", "dependencyDigest")}
    call("POST", releases, {**publish, "reason": "隔离环境边界验收"}, 201)
    stable = call("GET", releases)
    for n, e, limit in [(129, 512, 128), (128, 513, 512)]:
        body = {"revision": agent["revision"], "config": config(n, e)}
        error = call("PUT", path, body, 422)["error"]
        assert str(limit) in error["message"], error
        assert call("GET", path) == agent, "配置被改变"
        assert call("GET", main_graph) == head, "主图被改变"
        assert call("GET", releases) == stable, "稳定版被改变"

    def simple(i, key=""):
        graph = {"version": 1, "name": f"绑定样本{i}",
                 "nodes": [node("in", "start"), node("out", "end", {"template": "完成"})],
                 "edges": [edge("in", "out")]}
        if key:
            graph.update(workflowType="general", outputKey=key)
        return call("POST", "/workflows", {"graph": graph}, 201)["id"]

    tools = [{"name": f"echo{i}", "inputSchema": {"type": "object"}} for i in range(17)]
    server = call("POST", "/mcp/servers", {"name": "容量", "endpoint": rt.mock.url + "/mcp", "tools": tools})
    groups = {
        "libraries": [call("POST", "/knowledge-bases", {"name": f"测试库{i}"}, 201)["id"] for i in range(17)],
        "tools": [server["id"] + "/" + t["name"] for t in tools],
        "flows": [{"workflowId": simple(i)} for i in range(17)],
        "preprocessors": [simple(i, "field" + str(i)) for i in range(17)],
    }
    for key, entries in groups.items():
        draft = {"name": "绑定边界" + key, "persona": "核验", key: entries[:16]}
        accepted = call("POST", "/agents", {"id": uid(), "config": draft}, 201)
        assert len(accepted["config"][key]) == 16
        body = {"revision": agent["revision"], "config": {**draft, key: entries}}
        refused = call("PUT", path, body, 400)["error"]
        assert "16" in refused["message"], refused
    duplicate = [groups["preprocessors"][0], simple(17, "field0")]
    conflict = call("PUT", path, {"revision": agent["revision"], "config": {
        "name": "重名输出", "persona": "核验", "preprocessors": duplicate
    }}, 422)["error"]
    assert "同一" in conflict["message"] or "field0" in conflict["message"], conflict
    assert call("GET", path) == agent
    assert call("GET", main_graph) == head
    assert call("GET", releases) == stable


def main(launcher):
    mock = Mock()
    rt = Runtime(launcher, mock)
    try:
        rt.start()
        expand_limits(rt)
        print("013 AC-004 容量检查通过，含四类 16/17 绑定、重复键、128/129 节点、512/513 边及失败回滚。", flush=True)
        priority(rt)
        compare_branch(rt)
        print("013 AC-009/010 后端路由证据检查通过，含逆序、拒绝七种非法组合、九组条件对照、短路与老请求。")
    finally:
        rt.close()
        mock.close()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "deploy/java-test-service.sh")

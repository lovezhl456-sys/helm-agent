"""从五个出行 Agent 的旧调试运行中恢复最后一次能核实的子流程回执。"""
import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from configure import load_agents
from turns import reference_ids


SESSION_LIMIT = 64 * 1024


def source(node):
    return node["config"].get("origin", {})


def recover(db, run_id, master):
    run = db.execute("SELECT workflow_id,graph_json,input_text FROM runs WHERE id=?", (run_id,)).fetchone()
    if run["workflow_id"] != master:
        return "unverified", None
    graph = json.loads(run["graph_json"])
    nodes = {n["id"]: n for n in graph["nodes"]}
    if any(n["type"] == "variable" and n["config"].get("scope") == "session"
           and n["config"].get("key") == "sceneHistory" for n in nodes.values()):
        return "current_graph", None
    refs = reference_ids(run["input_text"])
    if len(refs) > 1:
        # 单凭同一消息中出现多个编号，不能证明它们属于同一事项。
        return "ambiguous_refs", None

    edges = {e["id"]: e for e in graph["edges"]}
    # 从运行时冻结的边恢复绑定，以免采用后来改名或重新连接的意图。
    bindings = [e for e in edges.values() if e.get("route", {}).get("kind") == "intent"
                and not source(nodes[e["from"]]) and nodes[e["to"]]["type"] == "flowInput"]
    ports = {(e["from"], e["port"]) for e in bindings}
    # 最早一版主图尚未绑定子流程，根汇合处仍然记录了一条兜底边。
    ports.update((e["from"], e["port"]) for e in edges.values() if e.get("route", {}).get("kind") == "default"
                 and nodes[e["from"]]["type"] == "converge" and not source(nodes[e["from"]]))
    actual = db.execute("SELECT edge_id,from_node,to_node,port FROM taken_edges WHERE run_id=?", (run_id,))
    selected = []
    downstream = {}
    for row in actual:
        e = edges.get(row["edge_id"])
        if not e or (e["from"], e["to"], e["port"]) != (row["from_node"], row["to_node"], row["port"]):
            return "unverified", None
        downstream.setdefault(e["from"], set()).add(e["to"])
        if (e["from"], e["port"]) in ports:
            selected.append(e)
    if len(selected) != 1:
        return "unverified", None
    edge = selected[0]
    kind = edge.get("route", {}).get("kind")
    if kind == "default":
        return "fallback", None
    entry = nodes[edge["to"]]
    if kind == "intent":
        routes = {edge["route"].get("intent")}
    elif kind == "rule":
        routes = {e["route"].get("intent") for e in bindings
                  if (e["from"], e["port"], e["to"]) == (edge["from"], edge["port"], edge["to"])}
    else:
        return "unverified", None
    if len(routes) != 1 or None in routes or "" in routes or "other" in routes:
        return "unverified", None
    origin = source(entry)
    if entry["type"] != "flowInput" or not origin.get("workflowId") or not origin.get("revision"):
        return "unverified", None

    # 交叉核对分流记录、实际经过的边、结束节点的输出以及子流程返回值。
    rows = db.execute("""
        SELECT node_id,output_json FROM run_nodes WHERE run_id=? AND status='succeeded'
        AND (node_type IN ('flowOutput','flowReturn') OR node_id=?)
    """, (run_id, edge["from"]))
    outputs = {row["node_id"]: json.loads(row["output_json"] or "{}") for row in rows}
    trace = outputs.get(edge["from"], {}).get("routeDecision", {})
    if (trace.get("edgeId"), trace.get("kind"), trace.get("condition"), trace.get("targetNode"), trace.get("workflow")) != (
            edge["id"], kind, edge["route"], entry["id"], origin):
        return "unverified", None
    reached = set()
    queue = [entry["id"]]
    while queue:
        node_id = queue.pop()
        if node_id not in reached:
            reached.add(node_id)
            queue.extend(downstream.get(node_id, ()))
    terminals = []
    for node_id in reached.intersection(outputs):
        n = nodes[node_id]
        o = source(n)
        if n["type"] == "flowOutput" and (o.get("workflowId"), o.get("revision")) == (origin["workflowId"], origin["revision"]):
            terminals.append(n)
    if len(terminals) != 1:
        return "unverified", None
    end = terminals[0]
    result_ids = downstream.get(end["id"], set())
    if len(result_ids) != 1:
        return "unverified", None
    result_id = next(iter(result_ids))
    result_node = nodes[result_id]
    result = outputs.get(result_id, {}).get("workflowResult", {})
    result_origin = source(result_node)
    if (result_node["type"] != "flowReturn" or result_origin != result.get("origin") or
            (result_origin.get("workflowId"), result_origin.get("revision")) != (origin["workflowId"], origin["revision"])):
        return "unverified", None
    outcome = source(end).get("nodeId")
    output = outputs[end["id"]]
    value = output.get("endValue", output.get("text"))
    if not outcome or value is None or value == "" or result.get("outputs") != [value]:
        return "unverified", None
    return "eligible", {"route": next(iter(routes)), "outcome": outcome, "detail": str(value)[:360], "refs": refs}


def migrate(db, apply, agent_ids):
    db.row_factory = sqlite3.Row
    db.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
    counts = Counter()
    has_store = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_scoped_sessions'").fetchone()
    sessions = db.execute("""
        SELECT s.id, a.workflow_id,
          (SELECT t.run_id FROM agent_turns t JOIN runs r ON r.id=t.run_id
           WHERE t.session_id=s.id AND r.status='succeeded' ORDER BY t.rowid DESC LIMIT 1) AS latest,
          EXISTS (SELECT 1 FROM agent_turns t JOIN runs r ON r.id=t.run_id WHERE t.session_id=s.id
                  AND r.terminal_ms IS NULL) AS active
        FROM agent_sessions s JOIN agents a ON a.id=s.agent_id WHERE a.id IN (?,?,?,?,?)
    """, agent_ids)
    for s in sessions:
        counts["sessions"] += 1
        if s["active"] or s["latest"] is None:
            counts["in_flight" if s["active"] else "no_success"] += 1
            continue
        scope = "debug:" + s["id"]
        row = db.execute("SELECT vars_json FROM agent_scoped_sessions WHERE scope_key=?", (scope,)).fetchone() if has_store else None
        raw = row["vars_json"] if row else "{}"
        try:
            existing = json.loads(raw)
        except (TypeError, ValueError):
            existing = None
        if not isinstance(existing, dict) or "sceneHistory" in existing:
            counts["existing" if isinstance(existing, dict) else "invalid_state"] += 1
            continue
        try:
            status, receipt = recover(db, s["latest"], s["workflow_id"])
        except (KeyError, TypeError, ValueError, AttributeError):
            # 早期快照或回执缺字段时，单独跳过该会话。
            status, receipt = "unverified", None
        if not receipt:
            counts[status] += 1
            continue
        history = json.dumps([receipt], ensure_ascii=False, separators=(",", ":"))
        # 在已有文档上仅设置新字段，保留其他变量的原有 JSON 值与类型。
        updated = db.execute("SELECT json_set(?, '$.sceneHistory', json(?))", (raw, history)).fetchone()[0]
        if len(updated.encode("utf-8")) > SESSION_LIMIT:
            counts["size_limit"] += 1
            continue
        counts["eligible"] += 1
        if apply:
            if not has_store:
                db.execute("CREATE TABLE agent_scoped_sessions(scope_key TEXT PRIMARY KEY, vars_json TEXT NOT NULL)")
                has_store = True
            db.execute("""INSERT INTO agent_scoped_sessions(scope_key,vars_json) VALUES(?,?)
                          ON CONFLICT(scope_key) DO UPDATE SET vars_json=excluded.vars_json""", (scope, updated))
            counts["applied"] += 1
    db.commit()
    return {key: counts[key] for key in ("sessions", "eligible", "applied", "existing", "no_success", "in_flight",
                                          "fallback", "ambiguous_refs", "unverified", "current_graph", "invalid_state", "size_limit")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="SQLite 数据库路径，默认只读预览")
    parser.add_argument("--apply", action="store_true", help="提交已核实的旧调试会话回执")
    parser.add_argument("--agent-map", required=True, type=Path, help="与 configure.py 相同的示例 Agent 映射 JSON")
    args = parser.parse_args()
    agent_ids = tuple(load_agents(args.agent_map).values())
    uri = args.database.resolve().as_uri() + ("?mode=rw" if args.apply else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True, timeout=15)) as db, db:
        print(json.dumps(migrate(db, args.apply, agent_ids), sort_keys=True))


if __name__ == "__main__":
    main()

package local.modelui.logs;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.Map;
import java.util.Set;
import local.modelui.access.TeamAccess;
import local.modelui.access.TeamEvidence;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.execution.Runs;
import local.modelui.integration.http.HttpAssetsCall;
import local.modelui.persistence.Db;
import local.modelui.persistence.RunState;
import local.modelui.persistence.SqlQuery;
import local.modelui.workflow.GraphOps;

import static local.modelui.core.Checks.cursor;
import static local.modelui.core.Checks.decoded;
import static local.modelui.core.Checks.id;
import static local.modelui.core.Checks.keyword;
import static local.modelui.core.Checks.known;
import static local.modelui.core.Checks.limit;
import static local.modelui.core.Checks.number;
import static local.modelui.core.Checks.optionalId;
import static local.modelui.core.Checks.position;
import static local.modelui.persistence.Db.all;
import static local.modelui.persistence.Db.now;
import static local.modelui.persistence.Db.one;

public final class Logs {
    static final String VISITED = "n.status NOT IN ('pending','skipped')";
    static final String STATE = "CASE WHEN n.status='pending' AND r.terminal_ms IS NOT NULL THEN 'unreached' ELSE n.status END";
    static final String NODE_TIME = "coalesce(n.started_ms,n.ended_ms,r.created_ms)";
    static final Set<String> NODE_STATES = Set.of("pending", "running", "waiting_approval", "succeeded",
            "failed", "skipped", "cancelled", "unreached");
    static final Set<String> RUN_STATES = Set.of("queued", "running", "waiting_approval", "succeeded", "failed", "cancelled");

    final Db db;

    public Logs(Db db) {
        this.db = db;
    }

    private static void nodeMatch(SqlQuery query) {
        query.add("(log_text(n.node_id,n.node_name,n.note) OR log_doc(n.input_json,n.output_json,n.error_json)"
                + " OR EXISTS (SELECT 1 FROM run_events e WHERE e.run_id=n.run_id AND e.node_id=n.node_id"
                + " AND e.kind LIKE 'mcp.%' AND log_doc(e.payload_json)))");
    }

    static ObjectNode requestSummary(JsonNode row, long at) {
        var summary = Runs.summary(row);
        long end = row.hasNonNull("terminal_ms") ? row.get("terminal_ms").asLong() : at;
        summary.put("durationMs", Math.max(0, end - row.path("created_ms").asLong()));
        summary.put("endedAt", Checks.stamp(row, "terminal_ms"));
        summary.put("workflowDeleted", row.hasNonNull("workflow_deleted_ms"));
        return summary;
    }

    static void nodeFilter(Map<String, String> filters, SqlQuery query) {
        String type = filters.get("nodeType");
        String state = filters.get("state");
        if (type != null && !GraphOps.catalog().path("types").has(type)) throw ApiError.invalid("节点类型无效。");
        if (state != null && !NODE_STATES.contains(state)) throw ApiError.invalid("节点状态无效。");
        query.filter("n.node_type", type);
        query.filter(STATE, state);
    }

    public JsonNode requests(Map<String, String> filters) {
        return db.read(c -> RequestIndex.query(c, filters));
    }

    static Long duration(JsonNode row, String state, long at) {
        if (!row.hasNonNull("started_ms")) return null;
        if (!row.hasNonNull("ended_ms") && !Set.of("running", "waiting_approval").contains(state)) return null;
        long end = row.hasNonNull("ended_ms") ? row.path("ended_ms").asLong() : at;
        return Math.max(0, end - row.path("started_ms").asLong());
    }

    public JsonNode trace(String runId, Map<String, String> filters) {
        known(filters, "q", "nodeType", "state");
        String term = keyword(filters.get("q"));
        SqlQuery query = traceQuery(runId, filters, term);
        return db.read(c -> {
            if (!term.isEmpty()) RequestIndex.install(c, term);
            var run = one(c, "SELECT r.*,w.deleted_ms AS workflow_deleted_ms,w.name AS live_name,w.revision AS live_revision,"
                    + RequestIndex.diagnostics() + " FROM runs r LEFT JOIN workflows w ON w.id=r.workflow_id WHERE r.id=?", runId);
            if (run == null) throw RunState.missing();

            long at = now();
            var rows = query.fetch(c);
            if (!term.isEmpty() && Db.mysql(c)) new MySqlLogSearch(c, term).markNodes(rows, false);
            var nodes = J.arr();
            for (var row : rows) nodes.add(traceNode(row, at));
            var summary = traceSummary(c, runId, run, rows, at);
            return J.obj("request", summary, "input", run.get("input_text"),
                    "outputs", decoded(run, "outputs_json"), "error", decoded(run, "error_json"), "nodes", nodes);
        });
    }

    private SqlQuery traceQuery(String runId, Map<String, String> filters, String term) {
        // 单个请求始终返回完整路径。筛选条件只给节点打 matches 标记，不能放进 WHERE。
        var query = new SqlQuery("SELECT n.*," + Runs.DEGRADED + "," + STATE + " AS state," + VISITED + " AS visited,"
                + " (SELECT min(e.seq) FROM run_events e WHERE e.run_id=n.run_id AND e.node_id=n.node_id"
                + " AND e.kind IN('node.started','node.failed','node.succeeded','node.cancelled')) AS first_seq,(1");
        if (!term.isEmpty() && !db.engine().equals("mysql")) {
            query.add(" AND ");
            nodeMatch(query);
        }
        nodeFilter(filters, query);
        query.add(") IS TRUE AS matches FROM run_nodes n JOIN runs r ON r.id=n.run_id WHERE r.id=?"
                + " ORDER BY visited DESC,first_seq IS NULL,first_seq,coalesce(n.started_ms,n.ended_ms),n.ordinal", runId);
        return query;
    }

    private static ObjectNode traceNode(JsonNode row, long at) {
        return J.obj(
                "nodeId", row.get("node_id"), "name", row.get("node_name"), "type", row.get("node_type"),
                "state", row.get("state"), "visited", row.path("visited").asInt() != 0,
                "matches", row.path("matches").asInt() != 0, "degraded", row.path("degraded").asInt() != 0,
                "note", row.get("note"), "startedAt", Checks.stamp(row, "started_ms"),
                "endedAt", Checks.stamp(row, "ended_ms"), "durationMs", duration(row, id(row, "state"), at));
    }

    private static ObjectNode traceSummary(Connection c, String runId, JsonNode run, ArrayNode rows, long at)
            throws SQLException {
        var summary = requestSummary(run, at);
        for (var row : rows) {
            if ("api".equals(id(row, "node_type")) && row.hasNonNull("output_json")
                    && HttpAssetsCall.exampleOrder(decoded(row, "output_json").path("apiCall"))) {
                summary.put("exampleOrder", true);
                break;
            }
        }
        if (run.hasNonNull("live_revision") && !run.hasNonNull("workflow_deleted_ms")) {
            summary.set("currentWorkflow", J.obj("name", run.get("live_name"), "revision", run.get("live_revision")));
        }

        var owner = one(c, "SELECT agent_id,'online' AS source FROM quality_requests WHERE id=? UNION ALL "
                + "SELECT s.agent_id,'debug' FROM agent_turns t JOIN agent_sessions s ON s.id=t.session_id WHERE t.run_id=? LIMIT 1",
                runId, runId);
        if (owner != null) {
            summary.set("agentId", owner.get("agent_id"));
            summary.set("trafficSource", owner.get("source"));
        }
        if ("running".equals(run.path("status").asText())) {
            var pause = one(c, "SELECT edge_id,payload_json FROM run_events WHERE run_id=? AND seq=? AND kind='edge.breakpoint_hit'",
                    runId, run.path("last_seq").asLong());
            if (pause != null) {
                var edge = decoded(pause, "payload_json");
                summary.set("pendingBreakpoint", J.obj("edgeId", pause.get("edge_id"), "from", edge.get("from"), "to", edge.get("to")));
            }
        }
        RequestIndex.decorate(c, summary, run);
        return summary;
    }

    public JsonNode nodes(Map<String, String> filters) {
        known(filters, "workflowId", "runId", "nodeId", "nodeType", "state", "q", "from", "to", "limit", "cursor");
        int size = limit(filters.get("limit"), 30, 100);
        String term = keyword(filters.get("q"));
        var query = new SqlQuery("SELECT r.id AS rid,r.name,r.status AS run_status,r.created_ms,r.workflow_id,r.workflow_revision,\n"
                + "  w.deleted_ms AS deleted,w.name AS current_name,n.*,"
                + "json_extract(n.error_json,'$.code') AS error_code,json_extract(n.error_json,'$.message') AS error_message,\n"
                + Runs.DEGRADED + "," + STATE + " AS state FROM runs r JOIN run_nodes n ON n.run_id=r.id"
                + " LEFT JOIN workflows w ON w.id=r.workflow_id WHERE 1=1");
        TeamAccess.filter(query, "workflows", "r.workflow_id");
        query.filter("r.workflow_id", optionalId(filters, "workflowId"));
        query.filter("r.id", optionalId(filters, "runId"));
        query.filter("n.node_id", filters.get("nodeId"));
        nodeFilter(filters, query);
        query.dateRange(filters, NODE_TIME);

        boolean mysqlSearch = db.engine().equals("mysql") && !term.isEmpty();
        if (!term.isEmpty() && !mysqlSearch) {
            query.add(" AND (log_text(r.name,w.name,r.id) OR ");
            nodeMatch(query);
            query.add(")");
        }
        applyNodeCursor(query, filters.get("cursor"));

        return db.read(c -> {
            if (!term.isEmpty()) RequestIndex.install(c, term);
            TeamEvidence.filter(c, query, false);

            // MySQL 在候选批次中过滤内容，取够命中的行后才能判断是否还有下一页。
            ArrayNode rows;
            if (mysqlSearch) {
                rows = new MySqlLogSearch(c, term).pageNodes(query, size + 1);
            } else {
                query.add(" ORDER BY r.created_ms DESC,r.id DESC,n.ordinal ASC LIMIT ?", size + 1);
                rows = query.fetch(c);
            }
            String next = null;
            if (rows.size() > size) {
                rows.remove(size);
                var last = rows.get(size - 1);
                next = cursor(last.get("created_ms"), last.get("rid"), last.get("ordinal"));
            }
            var items = J.arr();
            long at = now();
            for (var row : rows) items.add(nodeLog(row, at));
            return J.obj("items", items, "nextCursor", next);
        });
    }

    private static void applyNodeCursor(SqlQuery query, String cursor) {
        var pos = position(cursor, 3);
        if (pos == null) return;
        long ordinal = pos.get(2).asLong();
        if (ordinal < 0) throw ApiError.invalid("节点游标无效。");
        // 请求时间与 ID 降序，同一请求内的节点升序。取反后可用同一个小于号比较三列。
        query.add(" AND (r.created_ms,r.id,-n.ordinal)<(?,?,?)", pos.get(0).asLong(), pos.get(1).asText(), -ordinal);
    }

    private static ObjectNode nodeLog(JsonNode row, long at) {
        return J.obj(
                "workflowId", row.get("workflow_id"), "workflowRevision", row.get("workflow_revision"),
                "workflowName", row.get("name"), "workflowCurrentName", row.get("current_name"),
                "workflowDeleted", row.hasNonNull("deleted"), "runId", row.get("rid"), "runStatus", row.get("run_status"),
                "runCreatedAt", Checks.stamp(row, "created_ms"), "nodeId", row.get("node_id"),
                "nodeName", row.get("node_name"), "nodeType", row.get("node_type"), "ordinal", row.get("ordinal"),
                "state", row.get("state"), "startedAt", Checks.stamp(row, "started_ms"),
                "endedAt", Checks.stamp(row, "ended_ms"), "durationMs", duration(row, id(row, "state"), at),
                "degraded", row.path("degraded").asInt() != 0, "note", row.get("note"),
                "errorCode", row.get("error_code"), "errorMessage", row.get("error_message"));
    }

    public JsonNode timeline(String run, Map<String, String> filters) {
        known(filters, "after", "limit", "nodeId");
        int size = limit(filters.get("limit"), 30, 100);
        long after = filters.containsKey("after") ? number(filters.get("after")) : 0;
        String node = filters.get("nodeId");
        if (after < 0) throw ApiError.invalid("事件游标须为非负整数。");

        return db.read(c -> {
            var header = RunState.head(c, run);
            if (after > header.path("last_seq").asLong()) throw ahead();
            if (node != null && one(c, "SELECT 1 FROM run_nodes WHERE run_id=? AND node_id=?", run, node) == null) {
                throw Runs.nodeMissing();
            }
            // 节点的时间线还包含与之相连的入边和出边事件。
            var rows = all(c, """
               SELECT e.*,n.node_name,t.from_node,t.to_node,t.port FROM run_events e
               LEFT JOIN run_nodes n ON n.run_id=e.run_id AND n.node_id=e.node_id LEFT JOIN taken_edges t ON t.run_id=e.run_id AND t.edge_id=e.edge_id
               WHERE e.run_id=? AND e.seq>? AND (? IS NULL OR e.node_id=? OR t.from_node=? OR t.to_node=?) ORDER BY e.seq LIMIT ?
               """, run, after, node, node, node, node, size + 1);
            Long next = null;
            if (rows.size() > size) {
                rows.remove(size);
                next = rows.get(size - 1).path("seq").asLong();
            }

            var items = J.arr();
            for (var row : rows) {
                items.add(J.obj(
                        "seq", row.get("seq"), "kind", row.get("kind"), "at", Checks.stamp(row, "at_ms"),
                        "nodeId", row.get("node_id"), "nodeName", row.get("node_name"), "edgeId", row.get("edge_id"),
                        "fromNode", row.get("from_node"), "toNode", row.get("to_node"), "port", row.get("port"),
                        "data", decoded(row, "payload_json")));
            }
            return J.obj("runId", run, "status", header.get("status"), "lastSeq", header.get("last_seq"),
                    "items", items, "nextAfter", next);
        });
    }

    public static ApiError ahead() {
        return new ApiError(409, "CURSOR_AHEAD", "游标大于运行已提交的事件序号。");
    }
}

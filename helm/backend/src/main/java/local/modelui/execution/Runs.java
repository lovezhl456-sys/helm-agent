package local.modelui.execution;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.HashMap;
import java.util.Map;
import java.util.UUID;
import local.modelui.access.TeamAccess;
import local.modelui.access.TeamEvidence;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.core.Reply;
import local.modelui.integration.http.HttpAssets;
import local.modelui.integration.model.McpToolPolicy;
import local.modelui.integration.model.Providers;
import local.modelui.integration.model.ProvidersConfig;
import local.modelui.persistence.Db;
import local.modelui.persistence.RunState;
import local.modelui.persistence.SqlQuery;
import local.modelui.workflow.GraphOps;
import local.modelui.workflow.Workflows;

import static local.modelui.core.Checks.cursor;
import static local.modelui.core.Checks.decoded;
import static local.modelui.core.Checks.fields;
import static local.modelui.core.Checks.id;
import static local.modelui.core.Checks.limit;
import static local.modelui.core.Checks.optionalId;
import static local.modelui.core.Checks.position;
import static local.modelui.core.Checks.positive;
import static local.modelui.core.Checks.uuid;
import static local.modelui.persistence.Db.all;
import static local.modelui.persistence.Db.event;
import static local.modelui.persistence.Db.exec;
import static local.modelui.persistence.Db.now;
import static local.modelui.persistence.Db.one;

public final class Runs {
    public static final String DEGRADED = "EXISTS(SELECT 1 FROM run_events e WHERE e.run_id=n.run_id AND e.node_id=n.node_id AND e.kind='node.degraded') AS degraded";
    private static final int MAX_INPUT_BYTES = 16 * 1024;

    private final Db db;
    private final Providers providers;
    final Engine engine;
    private final RunBindings bindings;

    public Runs(Db db, Providers providers, Engine engine, RunBindings bindings) {
        this.db = db;
        this.providers = providers;
        this.engine = engine;
        this.bindings = bindings;
    }

    public static ApiError nodeMissing() {
        return new ApiError(404, "NODE_NOT_FOUND", "该运行没有此节点。");
    }

    public static ObjectNode summary(JsonNode row) {
        var result = J.obj(
                "runId", row.get("id"), "name", row.get("name"), "status", row.get("status"),
                "createdAt", Checks.stamp(row, "created_ms"), "updatedAt", Checks.stamp(row, "updated_ms"),
                "lastSeq", row.get("last_seq"));
        if (row.hasNonNull("workflow_id")) {
            result.set("workflowId", row.get("workflow_id"));
            result.set("workflowRevision", row.get("workflow_revision"));
        }
        return result;
    }

    static ObjectNode approval(JsonNode row) {
        return J.obj(
                "approvalId", row.get("id"), "runId", row.get("run_id"), "nodeId", row.get("node_id"),
                "status", row.get("status"), "prompt", row.get("prompt"),
                "createdAt", Checks.stamp(row, "created_ms"), "decidedAt", Checks.stamp(row, "decided_ms"));
    }

    static ObjectNode nodeSummary(JsonNode row, JsonNode node) {
        return J.obj(
                "nodeId", node.get("id"), "type", node.get("type"), "name", node.get("name"),
                "state", row.get("status"), "degraded", row.path("degraded").asInt() != 0,
                "note", row.get("note"), "error", decoded(row, "error_json"));
    }

    // 请求摘要用于幂等，原图摘要用于修订校验。展开子图后的执行快照另存自己的 graph_hash。
    private record Submission(String workflowId, Long revision, ObjectNode graph, String input,
                              String requestHash, String graphHash) {}

    private static Submission parseSubmission(JsonNode body, RunBindings.Turn turn) {
        boolean bound = body.has("workflowId") || body.has("workflowRevision");
        if (bound) fields(body, "graph", "input", "workflowId", "workflowRevision");
        else fields(body, "graph", "input");

        JsonNode rawInput = body.path("input");
        String input = rawInput.isTextual() ? rawInput.textValue() : null;
        if (input == null || GraphOps.trim(input).isEmpty()) throw ApiError.invalid("请输入测试问题。");
        if (input.getBytes(StandardCharsets.UTF_8).length > MAX_INPUT_BYTES) {
            throw new ApiError(413, "LIMIT_EXCEEDED", "输入文本超过 16 KiB。").at("input");
        }

        String workflowId = bound ? uuid(id(body, "workflowId")) : null;
        Long revision = bound ? positive(body.path("workflowRevision")) : null;
        ObjectNode graph = GraphOps.parse(body.path("graph"));
        var request = J.obj("graph", graph, "input", input);
        if (bound) {
            request.put("workflowId", workflowId);
            request.put("workflowRevision", revision);
        }
        if (turn != null) request.put("sessionId", turn.session()).put("agentId", turn.agent());
        return new Submission(workflowId, revision, graph, input, J.hash(request), J.hash(graph));
    }

    public Reply submit(String key, JsonNode body) {
        return submit(key, body, null);
    }

    public Reply submit(String key, JsonNode body, RunBindings.Turn turn) {
        return submit(key, body, turn, null);
    }

    public Reply submit(String key, JsonNode body, RunBindings.Turn turn, Preflight.Approval approval) {
        Submission request = parseSubmission(body, turn);
        Reply reply = db.tx(c -> {
            // 已受理的请求先返回旧结果。重试不受后续修订或当前队列容量影响。
            bindings.checkMessage(c, key);
            var existing = one(c, "SELECT * FROM runs WHERE idempotency_key=?", key);
            if (existing != null) return priorReply(c, key, request, turn, existing);

            if (request.workflowId() != null) {
                var current = Workflows.current(c, request.workflowId());
                if (current.path("revision").asLong() != request.revision()
                        || !request.graphHash().equals(J.hash(decoded(current, "graph_json")))) {
                    throw Workflows.stale();
                }
            }

            String agent = turn == null ? null : turn.agent();
            engine.capacity.admit(c, RunCapacity.Lane.DEBUG, agent);
            ObjectNode runGraph = prepareGraph(c, request, turn);
            engine.capacity.reserveWait(c, RunCapacity.Lane.DEBUG, agent, runGraph);
            JsonNode profile = prepareProfile(c, runGraph, turn, approval);
            HttpAssets.freeze(c, runGraph);

            String run = UUID.randomUUID().toString();
            enqueue(c, run, key, request.requestHash(), runGraph, request.input(), profile, request.workflowId(), request.revision());
            if (turn != null) bindings.recordTurn(c, turn, key, run);
            return new Reply(202, summary(RunState.head(c, run)));
        });
        // 唤醒发生在提交之后，避免执行器看不到新入队的节点和会话关联。
        if (reply.status() == 202) engine.wake();
        return reply;
    }

    private Reply priorReply(Connection c, String key, Submission request, RunBindings.Turn turn,
                                    JsonNode existing) throws SQLException {
        if (turn != null) {
            var prior = bindings.requirePrevious(c, key, turn, request.input());
            return new Reply(200, summary(prior));
        }
        if (!request.requestHash().equals(id(existing, "request_hash"))) {
            throw new ApiError(409, "IDEMPOTENCY_CONFLICT", "该提交键已对应不同的图或输入。");
        }
        return new Reply(200, summary(existing));
    }

    private ObjectNode prepareGraph(Connection c, Submission request, RunBindings.Turn turn) throws SQLException {
        ObjectNode graph = bindings.bindGraph(c, request.workflowId(), request.graph().deepCopy(), turn);
        TeamAccess.graph(graph);
        GraphOps.order(graph);
        return graph;
    }

    private JsonNode prepareProfile(Connection c, ObjectNode graph, RunBindings.Turn turn,
                                    Preflight.Approval approval) throws SQLException {
        JsonNode profile = providers.profile(graph);
        if (approval != null) {
            approval.requireReady(c, providers, graph, profile);
        } else if (graph.has("sourceScene")) {
            // 旧画布直接提交标明模板来源的图也不得绕过缺失依赖检查。
            Preflight.requireDependencies(c, providers, graph, profile);
        }
        for (var node : graph.path("nodes")) {
            var pinned = profile.path("nodes").path(node.path("id").asText());
            // Agent 和直接执行均须核对实际冻结的默认模型、备用模型及其配置。
            if (!pinned.has("toolPolicy") && !"strict".equals(pinned.path("toolCallMode").asText())) continue;
            TeamAccess.requireModel("debug", pinned);
            if (pinned.has("backup")) ProvidersConfig.backupBinding(node,pinned);
        }
        if (turn == null) return profile;

        ObjectNode conversation = profile.isObject() ? (ObjectNode) profile : J.obj();
        bindings.attachConversation(c, turn, conversation);
        return conversation;
    }

    public static void enqueue(Connection c, String run, String key, String hash, ObjectNode runGraph, String input,
                        JsonNode profile, String workflowId, Long revision) throws SQLException {
        long time = now();
        var order = GraphOps.order(runGraph);
        exec(c, """
                INSERT INTO runs(id,idempotency_key,request_hash,graph_hash,name,graph_json,input_text,engine_version,
                model_profile_json,status,created_ms,queued_ms,updated_ms,workflow_id,workflow_revision)
                VALUES(?,?,?,?,?,?,?,?,?,'queued',?,?,?,?,?)
                """, run, key, hash, J.hash(runGraph), id(runGraph, "name"), J.json(runGraph), input, "v1.0",
                J.json(profile), time, time, time, workflowId, revision);

        int ordinal = 0;
        for (JsonNode node : order) {
            exec(c, "INSERT INTO run_nodes(run_id,node_id,ordinal,node_type,status,node_name) VALUES(?,?,?,?,'pending',?)",
                    run, id(node, "id"), ordinal++, id(node, "type"), id(node, "name"));
        }
        event(c, run, "run.queued", null, null, J.obj("reason", "submitted"));
    }

    public JsonNode list(Map<String, String> filters) {
        int size = limit(filters.get("limit"), 20, 50);
        var mark = position(filters.get("cursor"), 2);
        String workflowId = optionalId(filters, "workflowId");
        return db.read(c -> {
            var query = new SqlQuery("SELECT r.* FROM runs r WHERE (r.created_ms,r.id)<(?,?) AND (? IS NULL OR r.workflow_id=?)");
            query.bind(mark == null ? Long.MAX_VALUE : mark.get(0).asLong(),
                    mark == null ? "" : mark.get(1).asText(), workflowId, workflowId);
            TeamAccess.filter(query, "workflows", "r.workflow_id");
            TeamEvidence.filter(c, query, false);
            query.add(" ORDER BY r.created_ms DESC,r.id DESC LIMIT ?", size + 1);

            var rows = query.fetch(c);
            String next = null;
            if (rows.size() > size) {
                rows.remove(size);
                var last = rows.get(size - 1);
                next = cursor(last.get("created_ms"), last.get("id"));
            }
            var items = J.arr();
            rows.forEach(row -> items.add(summary(row)));
            return J.obj("items", items, "nextCursor", next);
        });
    }

    private static Map<String, JsonNode> nodeMap(JsonNode graph) {
        Map<String, JsonNode> byId = new HashMap<>();
        for (var node : graph.path("nodes")) byId.put(id(node, "id"), node);
        return byId;
    }

    public JsonNode snapshot(String run) {
        return db.read(c -> {
            var header = RunState.head(c, run);
            JsonNode graph = decoded(header, "graph_json");
            var byId = nodeMap(graph);
            var nodes = J.arr();
            String nodeSql = "SELECT n.node_id,n.status,n.note,n.error_json," + DEGRADED
                    + " FROM run_nodes n WHERE n.run_id=? ORDER BY n.ordinal";
            for (var row : all(c, nodeSql, run)) {
                nodes.add(nodeSummary(row, byId.get(id(row, "node_id"))));
            }
            var edges = J.arr();
            for (var row : all(c, "SELECT edge_id FROM taken_edges WHERE run_id=? ORDER BY rowid", run)) {
                edges.add(row.get("edge_id"));
            }
            var pending = one(c, "SELECT * FROM approvals WHERE run_id=? AND status='pending'", run);
            var breakpoint = pendingBreakpoint(c, run);
            var result = J.obj(
                    "run", summary(header), "graph", graph, "input", header.get("input_text"),
                    "nodes", nodes, "takenEdges", edges,
                    "pendingApproval", pending == null ? null : approval(pending),
                    "pendingBreakpoint", breakpoint,
                    "outputs", header.hasNonNull("outputs_json") ? decoded(header, "outputs_json") : J.arr(),
                    "error", decoded(header, "error_json"));
            if (header.hasNonNull("workflow_id")) {
                result.put("workflowAvailable", one(c, "SELECT 1 FROM workflows WHERE id=? AND deleted_ms IS NULL",
                        id(header, "workflow_id")) != null);
            }
            return result;
        });
    }

    private static ObjectNode pendingBreakpoint(Connection c, String run) throws SQLException {
        // 最新事件仍是命中断点时，才可展示待放行的边和上游节点输出。
        var edge = one(c, """
                SELECT t.edge_id,t.from_node,t.to_node,n.output_json FROM runs r JOIN run_events e ON e.run_id=r.id AND e.seq=r.last_seq
                JOIN taken_edges t ON t.run_id=r.id AND t.edge_id=e.edge_id JOIN run_nodes n ON n.run_id=r.id AND n.node_id=t.from_node
                WHERE r.id=? AND r.status='running' AND e.kind='edge.breakpoint_hit'
                """, run);
        if (edge == null) return null;
        return J.obj("edgeId", edge.get("edge_id"), "from", edge.get("from_node"), "to", edge.get("to_node"),
                "payload", decoded(edge, "output_json"));
    }

    static JsonNode receipt(JsonNode row) {
        Long duration = row.hasNonNull("finished_ms")
                ? Math.max(0, row.path("finished_ms").asLong() - row.path("intent_ms").asLong()) : null;
        return J.obj(
                "attemptId", row.get("attempt_id"), "status", row.get("status"),
                "providerLabel", row.get("provider_label"), "serviceTier", row.get("service_tier"),
                "responseText", row.get("response_text"), "requestedModel", row.get("requested_model"),
                "returnedModel", row.get("returned_model"), "completionId", row.get("completion_id"),
                "providerRequestId", row.get("provider_request_id"), "finishReason", row.get("finish_reason"),
                "usage", decoded(row, "usage_json"), "httpStatus", row.get("http_status"),
                "request", decoded(row, "request_json"), "intentAt", Checks.stamp(row, "intent_ms"),
                "finishedAt", Checks.stamp(row, "finished_ms"), "durationMs", duration);
    }

    public JsonNode detail(String run, String node) {
        return db.read(c -> {
            var header = RunState.head(c, run);
            var definition = nodeMap(decoded(header, "graph_json")).get(node);
            if (definition == null) throw nodeMissing();

            var row = one(c, "SELECT n.*," + DEGRADED + " FROM run_nodes n WHERE n.run_id=? AND n.node_id=?", run, node);
            var call = one(c, "SELECT * FROM model_calls WHERE run_id=? AND node_id=?", run, node);
            var result = J.obj(
                    "node", nodeSummary(row, definition), "input", decoded(row, "input_json"),
                    "output", decoded(row, "output_json"), "modelCall", call == null ? null : receipt(call));

            var decision = one(c, "SELECT payload_json FROM run_events WHERE run_id=? AND node_id=? AND kind='route.decided' ORDER BY seq DESC LIMIT 1",
                    run, node);
            if (decision != null) result.set("routing", decoded(decision, "payload_json"));
            var config = definition.path("config");
            if (config.has("origin")) result.set("origin", config.get("origin"));
            if (config.has("mcpTools") || config.has("backupModelId") || config.has("allowFencedExamples")) {
                result.set("toolEvents", toolEvents(c, run, node));
                var binding = decoded(header, "model_profile_json").path("nodes").path(node);
                McpToolPolicy.describe(binding, result);
            }
            if ("human".equals(id(definition, "type"))) {
                var decisionRow = one(c, "SELECT * FROM approvals WHERE run_id=? AND node_id=?", run, node);
                if (decisionRow != null) result.set("approval", approval(decisionRow));
            }
            return result;
        });
    }

    private static ArrayNode toolEvents(Connection c, String run, String node) throws SQLException {
        var events = J.arr();
        String query = "SELECT * FROM run_events WHERE run_id=? AND node_id=?"
                + " AND (kind LIKE 'mcp.%' OR kind='model.continued') ORDER BY seq";
        for (var row : all(c, query, run, node)) {
            events.add(J.obj("seq", row.get("seq"), "kind", row.get("kind"),
                    "at", Checks.stamp(row, "at_ms"), "data", decoded(row, "payload_json")));
        }
        return events;
    }
}

package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.sql.Connection;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

/** 状态行与可重放事件在调用方提供的同一写事务内更新。 */
final class EngineTransitions {
    private final Db db;
    static final String VERSION = "v1.0";

    EngineTransitions(Db db) {
        this.db = db;
    }

    static ApiError conflict(String message) {
        return new ApiError(409, "STATE_CONFLICT", message);
    }

    static ApiError runtime(String code, String message) {
        return new ApiError(422, code, message);
    }

    static ObjectNode head(Connection c, String run) throws Exception {
        ObjectNode row = Db.one(c, "SELECT * FROM runs WHERE id=?", run);
        if (row == null) {
            throw new ApiError(404, "RUN_NOT_FOUND", "未找到运行，或该运行已过保存期。");
        }
        return row;
    }

    static void active(Connection c, String run) throws Exception {
        ObjectNode state = Db.one(c, "SELECT status FROM runs WHERE id=?", run);
        if (state == null || !"running".equals(state.path("status").asText())) {
            throw conflict("运行状态已经变化。");
        }
    }

    record Claim(String run,long queueMs) {}
    // 游标只影响领取顺序，重启后从最早入队的 Agent 继续。队列和待办本身始终来自数据库。
    private volatile String lastOnlineAgent;

    Claim claim(RunCapacity.Lane lane) {
        // 空闲 worker 的例行检查使用短读，避免没有任务时反复争抢 SQLite 写锁。
        String queue=RunCapacity.SOURCE+"WHERE r.status='queued' AND "+lane.filter;
        boolean queued = db.read(c -> Db.one(c, "SELECT 1 AS found"+queue+" LIMIT 1") != null);
        if (!queued) return null;
        if (Db.probes() && "worker-claim".equals(System.getenv("MODEL_UI_TEST_BARRIER"))) {
            // 两个运行线程在读到排队项后同时停住，验收领取竞争时仍走真实事务。
            System.err.println("WORKER_CLAIM_READY " + Thread.currentThread().getId());
            QualityProbe.pause(db.dir, "worker-claim");
        }
        return db.tx(c -> {
            String after=lane==RunCapacity.Lane.ONLINE?lastOnlineAgent:null;
            String next="SELECT r.id,r.queued_ms,q.agent_id"+queue;
            ObjectNode row = after==null ? Db.one(c,next+" ORDER BY r.queued_ms,r.id LIMIT 1")
                    : Db.one(c,next+" ORDER BY CASE WHEN q.agent_id>? THEN 0 ELSE 1 END,q.agent_id,r.queued_ms,r.id LIMIT 1",after);
            if (row == null) return null;
            String run = row.path("id").asText();
            if (Db.exec(c, "UPDATE runs SET status='running' WHERE id=? AND status='queued'", run) != 1) return null;
            if(QualityRouting.stopped(c,run)){
                cancel(c,run);
                return null;
            }
            long elapsed=Db.now()-row.path("queued_ms").asLong();
            Db.event(c, run, "run.started", null, null, J.obj());
            if(lane==RunCapacity.Lane.ONLINE)lastOnlineAgent=row.path("agent_id").asText();
            return new Claim(run,elapsed);
        });
    }

    static List<JsonNode> nextEdges(JsonNode graph, JsonNode node, String port) {
        List<JsonNode> result = new ArrayList<>();
        String source = node.path("id").asText();
        for (JsonNode edge : graph.path("edges")) {
            if (source.equals(edge.path("from").asText()) && port.equals(edge.path("port").asText())) {
                result.add(edge);
            }
        }
        if (!node.path("type").asText().equals("end") && result.isEmpty()) throw deadEnd(source, port);
        return result;
    }

    static ApiError deadEnd(String source, String port) {
        String name = switch (port) {
            case "yes" -> "「是」";
            case "no" -> "「否」";
            default -> "输出";
        };
        return runtime("NODE_DEAD_END", name + "端口尚未连接，请接到下游节点。").node(source);
    }

    static Engine.Result complete(Connection c, String run, NodeExecution execution,
                                  NodeFallback.Action action, ApiError cause) throws Exception {
        var step = action.step();
        var output = step.output();
        output.remove("nodes");
        String key = execution.id(), note = execution.note(action);
        JsonNode diagnostic = execution.ownDiagnostic(action);
        if (diagnostic != null) {
            JsonNode error = cause != null ? cause.data() : diagnostic;
            Db.exec(c,"UPDATE run_nodes SET error_json=? WHERE run_id=? AND node_id=?", J.json(error),run,key);
            Db.event(c,run,"node.degraded",key,null,J.obj("degradation",diagnostic,"note",note,"terminal",action.terminal()));
        }
        if (!action.terminal()) {
            List<String> taken = finish(c,run,execution.graph(),execution.node(),output,step.port(),note);
            return new Engine.Result(output,taken);
        }

        // 安全答复与节点回执同时提交。此路径既不选原成功边，也不调用会话变量的提交。
        long now = Db.now();
        output.put("terminal",true);
        GraphOps.outputLimit(output);
        Db.exec(c,"UPDATE run_nodes SET status='succeeded',output_json=?,note=?,ended_ms=? WHERE run_id=? AND node_id=?",
                J.json(output),note,now,run,key);
        Db.event(c,run,"node.succeeded",key,null,J.obj("note",note));
        for (JsonNode sibling : Db.all(c,"SELECT node_id FROM run_nodes WHERE run_id=? AND status='running'",run)) {
            String other = sibling.path("node_id").asText();
            Db.exec(c,"UPDATE run_nodes SET status='cancelled',ended_ms=? WHERE run_id=? AND node_id=?",now,run,other);
            Db.event(c,run,"node.cancelled",other,null,J.obj("reason","fallback_reply"));
        }
        Db.exec(c,"UPDATE run_nodes SET status='skipped',ended_ms=? WHERE run_id=? AND status='pending'",now,run);
        Db.exec(c,"UPDATE model_calls SET status='unknown',finished_ms=? WHERE run_id=? AND status='dispatching'",now,run);
        Db.exec(c,"UPDATE runs SET status='succeeded',outputs_json=?,terminal_ms=? WHERE id=?",
                J.json(J.arr(execution.reply(action))),now,run);
        Db.event(c,run,"run.succeeded",null,null,J.obj("degraded",true,"terminal",true,"nodeId",key));
        return null;
    }

    static List<String> finish(Connection c, String run, JsonNode graph, JsonNode node,
                               ObjectNode output, String port, String note) throws Exception {
        ObjectNode decision=J.obj();
        var candidates=nextEdges(graph,node,port);
        JsonNode scope=GraphRoutes.withAncestors(c,run,node.path("id").asText(),candidates,output);
        List<JsonNode> downstream=GraphRoutes.select(c,graph,candidates,scope,decision);
        if(!decision.isEmpty()){
            JsonNode edge=downstream.get(0),target=findNode(graph,edge.path("to").asText());
            var trace=J.obj("kind",decision.get("kind"),"edgeId",edge.get("id"),"condition",edge.get("route"),
                    "targetNode",target.get("id"),"targetName",target.get("name"));
            if(target.path("config").has("origin"))trace.set("workflow",target.path("config").get("origin"));
            if("default".equals(decision.path("kind").asText())&&decision.has("missingInput"))trace.set("missingInput",decision.get("missingInput"));
            output.set("routeDecision",trace);
        }
        GraphOps.outputLimit(output);
        List<String> taken = new ArrayList<>(downstream.size());
        String key = node.path("id").asText();
        Db.exec(c, """
                UPDATE run_nodes SET status='succeeded', output_json=?, note=?, ended_ms=?
                WHERE run_id=? AND node_id=?
                """, J.json(output), note, Db.now(), run, key);
        Db.event(c, run, "node.succeeded", key, null, J.obj("note", note));
        if(!decision.isEmpty()) Db.event(c,run,"route.decided",key,decision.path("selectedEdgeId").asText(),decision);
        for (JsonNode edge : downstream) {
            String edgeId = edge.path("id").asText();
            Db.exec(c, "INSERT INTO taken_edges(run_id,edge_id,from_node,port,to_node) VALUES(?,?,?,?,?)",
                    run, edgeId, key, port, edge.path("to").asText());
            Db.event(c, run, "edge.taken", null, edgeId, J.obj());
            taken.add(edgeId);
        }
        return taken;
    }

    static void fail(Connection c, String run, String node, ApiError reason) throws Exception {
        long at = Db.now();
        ObjectNode error = reason.data().deepCopy();
        if (node != null) {
            error.put("nodeId", node);
            Db.exec(c, "UPDATE run_nodes SET status='failed',ended_ms=?,error_json=? WHERE run_id=? AND node_id=?",
                    at, J.json(error), run, node);
            Db.event(c, run, "node.failed", node, null, J.obj("error", error));
        }
        for(JsonNode sibling:Db.all(c,"SELECT node_id FROM run_nodes WHERE run_id=? AND status='running'",run)){
            String other=sibling.path("node_id").asText();
            Db.exec(c,"UPDATE run_nodes SET status='cancelled',ended_ms=? WHERE run_id=? AND node_id=?",at,run,other);
            Db.event(c,run,"node.cancelled",other,null,J.obj("reason","sibling_failed"));
        }
        Db.exec(c,"UPDATE model_calls SET status='unknown',finished_ms=? WHERE run_id=? AND status='dispatching'",at,run);
        Db.exec(c, "UPDATE runs SET status='failed',terminal_ms=?,error_json=? WHERE id=?", at, J.json(error), run);
        Db.event(c, run, "run.failed", null, null, J.obj("error", error));
    }

    private static JsonNode findNode(JsonNode graph, String id) {
        for (JsonNode node : graph.path("nodes")) {
            if (id.equals(node.path("id").asText())) return node;
        }
        throw runtime("INTERNAL_ERROR", "运行快照缺少节点。");
    }

    void waitForApproval(String run, NodeExecution execution, String prompt, java.util.Map<String,JsonNode> values) {
        db.tx(c -> {
            active(c, run);
            String node = execution.id();
            var preview = ApprovalActions.prepare(c, execution, prompt, values);
            String approval = UUID.randomUUID().toString();
            Db.exec(c, "INSERT INTO approvals(id,run_id,node_id,status,prompt,created_ms) VALUES(?,?,?,'pending',?,?)",
                    approval, run, node, preview.prompt(), Db.now());
            Db.exec(c, "UPDATE run_nodes SET status='waiting_approval' WHERE run_id=? AND node_id=?", run, node);
            Db.exec(c, "UPDATE runs SET status='waiting_approval' WHERE id=?", run);
            ObjectNode request = J.obj("approvalId", approval);
            if (!preview.seals().isEmpty()) request.set(ApprovalActions.SEALS, preview.seals());
            Db.event(c, run, "approval.requested", node, null, request);
            Db.event(c, run, "run.waiting_approval", null, null, J.obj());
            return null;
        });
    }

    private static ObjectNode approval(ObjectNode row) {
        return J.obj("approvalId", row.path("id").asText(), "runId", row.path("run_id").asText(),
                "nodeId", row.path("node_id").asText(), "status", row.path("status").asText(),
                "prompt", row.path("prompt").asText(), "createdAt", Db.stamp(row.path("created_ms").asLong()),
                "decidedAt", row.hasNonNull("decided_ms") ? Db.stamp(row.path("decided_ms").asLong()) : null);
    }

    ObjectNode decide(String run, String approvalId, boolean accepted) {
        return db.tx(c -> {
            ObjectNode runRow = head(c, run);
            ObjectNode row = Db.one(c, "SELECT * FROM approvals WHERE run_id=? AND id=?", run, approvalId);
            if (row == null) throw new ApiError(404, "APPROVAL_NOT_FOUND", "此运行没有该审批。");
            if(QualityRouting.stopped(c,run))throw conflict("该版本已经停流，不能再放行此请求。");
            String target = accepted ? "approved" : "rejected";
            if (target.equals(row.path("status").asText())) return approval(row);
            if (!"pending".equals(row.path("status").asText()) ||
                    !"waiting_approval".equals(runRow.path("status").asText())) {
                throw conflict("该审批已经结束或运行已停止。");
            }
            String key = row.path("node_id").asText();
            if (Db.exec(c,"UPDATE approvals SET status=?,decided_ms=? WHERE id=? AND status='pending'",
                    target, Db.now(), approvalId) != 1) throw conflict("审批决定已变化。");
            ObjectNode changed = Db.one(c,"SELECT * FROM approvals WHERE id=?",approvalId);
            Db.event(c, run, "approval.resolved", key, null, J.obj("approvalId", approvalId, "approvalStatus", target));
            if (!accepted) {
                fail(c, run, key, runtime("APPROVAL_REJECTED", "审核人已拒绝本次结果。"));
                return approval(changed);
            }
            JsonNode graph = J.parse(runRow.path("graph_json").asText());
            JsonNode node = findNode(graph, key);
            ObjectNode input = Db.one(c, "SELECT input_json FROM run_nodes WHERE run_id=? AND node_id=?", run, key);
            JsonNode recorded = J.parse(input.path("input_json").asText());
            ObjectNode output;
            if (recorded.isArray()) {
                List<JsonNode> parts = new ArrayList<>();
                recorded.forEach(parts::add);
                output = GraphOps.inputs(parts, "").context();
            } else {
                output = ((ObjectNode) recorded).deepCopy();
            }
            output.remove(ApprovalActions.SEALS);
            output.put("approved", true);
            var event = Db.one(c, "SELECT payload_json FROM run_events WHERE run_id=? AND node_id=? AND kind='approval.requested' ORDER BY seq DESC LIMIT 1", run, key);
            if (event != null) {
                var request = Checks.decoded(event, "payload_json");
                if (approvalId.equals(request.path("approvalId").asText()) && request.has(ApprovalActions.SEALS))
                    output.set(ApprovalActions.SEALS, request.get(ApprovalActions.SEALS));
            }
            try {
                finish(c, run, graph, node, output, "next", "已通过");
            } catch (ApiError error) {
                // 可归因于节点的验证错误均在 finish 修改数据之前产生。
                if (!"DATA_LIMIT".equals(error.code) && !"NODE_DEAD_END".equals(error.code)) throw error;
                fail(c, run, key, error);
                return approval(changed);
            }
            requeue(c, run, "approved");
            return approval(changed);
        });
    }

    static String pausedEdge(Connection c, String run) throws Exception {
        ObjectNode row = Db.one(c, """
                SELECT e.edge_id FROM runs r JOIN run_events e ON e.run_id=r.id AND e.seq=r.last_seq
                WHERE r.id=? AND r.status='running' AND e.kind='edge.breakpoint_hit'
                """, run);
        return row == null ? null : row.path("edge_id").asText();
    }

    private static boolean released(Connection c, String run, String edge) throws Exception {
        return Db.one(c, """
                SELECT 1 AS found FROM run_events
                WHERE run_id=? AND edge_id=? AND kind='edge.breakpoint_released' LIMIT 1
                """, run, edge) != null;
    }

    boolean pause(String run, JsonNode edge) {
        return db.tx(c -> {
            active(c, run);
            String edgeId = edge.path("id").asText();
            if (released(c, run, edgeId)) return false;
            Db.event(c, run, "edge.breakpoint_hit", null, edgeId,
                    J.obj("from", edge.get("from"), "to", edge.get("to"), "rule", edge.get("breakpoint")));
            return true;
        });
    }

    private static void requeue(Connection c, String run, String reason) throws Exception {
        Db.exec(c, "UPDATE runs SET status='queued',queued_ms=? WHERE id=?", Db.now(), run);
        Db.event(c, run, "run.queued", null, null, J.obj("reason", reason));
    }

    ObjectNode release(String run, String edge) {
        return db.tx(c -> {
            head(c, run);
            if(QualityRouting.stopped(c,run))throw conflict("该版本已经停流，不能再放行此断点。");
            ObjectNode receipt = J.obj("edgeId", edge, "released", true);
            if (released(c, run, edge)) return receipt;
            if (!edge.equals(pausedEdge(c, run))) throw conflict("请求当前没有停在这条连线上。");
            Db.event(c, run, "edge.breakpoint_released", null, edge, J.obj());
            requeue(c, run, "breakpoint_released");
            return receipt;
        });
    }

    ObjectNode cancel(String run) {
        return db.tx(c -> cancel(c,run));
    }

    private static ObjectNode cancel(Connection c,String run) throws Exception {
            ObjectNode row = head(c, run);
            String state = row.path("status").asText();
            if (state.equals("cancelled")) return Runs.summary(row);
            if (state.equals("succeeded") || state.equals("failed")) throw conflict("运行已结束。");
            long at = Db.now();
            cancelApprovals(c, run, at);
            Db.exec(c, "UPDATE model_calls SET status='unknown',finished_ms=? WHERE run_id=? AND status='dispatching'", at, run);
            ArrayNode nodes = Db.all(c, "SELECT node_id FROM run_nodes WHERE run_id=? AND status IN ('running','waiting_approval')", run);
            Db.exec(c, "UPDATE run_nodes SET status='cancelled',ended_ms=? WHERE run_id=? AND status IN ('running','waiting_approval')", at, run);
            for (JsonNode n : nodes) Db.event(c, run, "node.cancelled", n.path("node_id").asText(), null, J.obj());
            Db.exec(c, "UPDATE runs SET status='cancelled',terminal_ms=? WHERE id=?", at, run);
            Db.event(c, run, "run.cancelled", null, null, J.obj());
            return Runs.summary(head(c, run));
    }

    private static String cancelApprovals(Connection c, String run, long at) throws Exception {
        ArrayNode rows = Db.all(c, "SELECT id,node_id FROM approvals WHERE run_id=? AND status='pending'", run);
        Db.exec(c, "UPDATE approvals SET status='cancelled',decided_ms=? WHERE run_id=? AND status='pending'", at, run);
        String lastNode = null;
        for (JsonNode a : rows) {
            lastNode = a.path("node_id").asText();
            Db.event(c, run, "approval.resolved", lastNode, null, J.obj("approvalId", a.get("id"), "approvalStatus", "cancelled"));
        }
        return lastNode;
    }

    void recoverAll() {
        ArrayNode ids = db.read(c -> Db.all(c, "SELECT id FROM runs WHERE terminal_ms IS NULL"));
        for (JsonNode row : ids) recover(row.path("id").asText());
    }

    void recover(String run) {
        db.tx(c -> {
            ObjectNode row = Db.one(c, "SELECT status,engine_version,workflow_id FROM runs WHERE id=? AND terminal_ms IS NULL", run);
            if (row == null) return null;
            ArrayNode intents = Db.all(c, "SELECT node_id FROM model_calls WHERE run_id=? AND status='dispatching' ORDER BY intent_ms,node_id", run);
            ObjectNode http=Db.one(c,"SELECT node_id,output_json FROM run_nodes WHERE run_id=? AND node_type='api' AND status='running' LIMIT 1",run);
            if (http!=null) {
                JsonNode receipt=J.parse(http.path("output_json").asText(null)).path("apiCall");
                ApiError error="received".equals(receipt.path("delivery").asText())
                    ?runtime("API_RECEIPT_RECORDED","服务中断前已收到接口响应，未重新发送。请核对回执。").detail("apiCall",receipt)
                    :runtime("API_OUTCOME_UNKNOWN","服务中断，无法确认接口是否已收到请求。");
                fail(c,run,http.path("node_id").asText(),error);
            } else if (!intents.isEmpty()) {
                Db.exec(c, "UPDATE model_calls SET status='unknown',finished_ms=? WHERE run_id=? AND status='dispatching'", Db.now(), run);
                JsonNode graph = Checks.decoded(head(c,run),"graph_json");
                boolean onlyBuiltins = VERSION.equals(row.path("engine_version").asText()) && row.path("status").asText().equals("running");
                for (JsonNode intent : intents) {
                    JsonNode config = findNode(graph,intent.path("node_id").asText()).path("config");
                    boolean builtin = GeneralWorkflows.builtIn(row.path("workflow_id").asText(""))
                            || GeneralWorkflows.builtIn(config.path("origin").path("workflowId").asText(""));
                    if (!builtin || !config.path("mcpTools").isEmpty()) onlyBuiltins = false;
                }
                // 仅对纯前置恢复拓扑；原模型调用保持 unknown，执行器读取该回执直接降级。
                if (onlyBuiltins) requeue(c,run,"preprocessor_interrupted");
                else fail(c, run, intents.get(0).path("node_id").asText(), runtime("MODEL_OUTCOME_UNKNOWN", "模型发送意图已记录，重启后无法确认回执。本次调用未重发。"));
            } else if (!VERSION.equals(row.path("engine_version").asText())) {
                String awaitingNode = cancelApprovals(c, run, Db.now());
                fail(c, run, awaitingNode, runtime("ENGINE_VERSION_CHANGED", "原运行使用的引擎版本已变更。"));
            } else if (row.path("status").asText().equals("running") && pausedEdge(c, run) == null) {
                requeue(c, run, "restart");
            }
            return null;
        });
    }

    static final long RETENTION_MS=ArchiveRetention.WINDOW_MS;

    boolean cleanup() {
        // 每批独立短事务，积压时让出写锁并尽快再调度，不阻塞启动直至全部历史清空。
        for(int i=0;i<3&&!db.draining();i++)if(!db.tx(ArchiveRetention::batch))return false;
        return true;
    }
}

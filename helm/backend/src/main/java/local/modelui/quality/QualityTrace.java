package local.modelui.quality;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.List;
import java.util.Set;
import java.util.concurrent.CancellationException;
import java.util.function.Consumer;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.execution.trace.CallTrace;
import local.modelui.execution.trace.RunTrace;
import local.modelui.persistence.Db;
import local.modelui.persistence.RunState;
import local.modelui.quality.data.ReleaseState;
import local.modelui.quality.runtime.RequestEvidence;
import local.modelui.quality.traffic.QualityRouting;

import static local.modelui.quality.data.QualityStore.get;
import static local.modelui.quality.data.QualityStore.id;
import static local.modelui.quality.data.QualityStore.md5;
import static local.modelui.quality.data.QualityStore.require;
import static local.modelui.quality.data.QualityStore.save;

/** 在请求的真实派发边界记录证据。每个并行分支独立安装上下文，退出节点时无条件清理。 */
public final class QualityTrace implements RunTrace {
    private final Db db;

    public QualityTrace(Db db) {
        this.db = db;
    }

    @Override
    public boolean stopped(Connection c, String run) throws SQLException {
        return ReleaseState.stopped(c, run);
    }

    @Override
    public boolean dispatch(String run, JsonNode profile) {
        if (!profile.path("qualityRun").asBoolean()) return true;
        return db.tx(c -> {
            RunState.requireRunning(c, run);
            if (stopped(c, run)) return false;
            var request = require(c, "requests", run);
            if (!request.hasNonNull("exposedAt")) {
                QualityRouting.exposed(c, request);
                request.put("exposedAt", Db.stamp(Db.now()));
            }
            request.put("status", "running");
            save(c, "requests", request);
            return true;
        });
    }

    @Override
    public CallTrace attach(Consumer<String> cancel, String run, ObjectNode node, JsonNode profile) {
        if (!profile.path("qualityRun").asBoolean()) return CallTrace.untracked();
        return CallTrace.open(new NodeCalls(cancel, run, node));
    }

    private final class NodeCalls implements CallTrace.Recorder {
        private final Consumer<String> cancel;
        private final String run;
        private final JsonNode node;

        private NodeCalls(Consumer<String> cancel, String run, JsonNode node) {
            this.cancel = cancel;
            this.run = run;
            this.node = node;
        }

        @Override
        public CallTrace.Attempt begin(String type, String target, JsonNode input, int round) {
            var row = db.tx(c -> {
                RunState.requireRunning(c, run);
                if (stopped(c, run)) return null;
                var request = require(c, "requests", run);
                var call = newAttempt(request, type, target, input, round);
                assignCallId(c, call, type, target, round);
                return save(c, "calls", call);
            });
            if (row == null) {
                cancel.accept(run);
                throw new CancellationException();
            }
            return new RecordedAttempt(row);
        }

        private ObjectNode newAttempt(JsonNode request, String type, String target, JsonNode input, int round) {
            String nodeId = node.path("id").asText();
            JsonNode config = node.path("config");
            String attemptId = id();
            var row = J.obj("id", attemptId, "agentId", request.get("agentId"), "runId", run, "parentId", run,
                    "nodeId", nodeId, "targetId", target, "type", type, "instancePath", RequestEvidence.path(node), "origin", config.get("origin"),
                    "releaseId", request.get("releaseId"), "attemptId", attemptId, "round", round, "input", input.deepCopy(),
                    "inputMd5", md5(input), "attempt", 1, "selectedAttempt", false, "reusable", false,
                    "resultSource", "executed", "status", "dispatching", "startedAt", Db.stamp(Db.now()));
            String field = switch (type) {
                case "llm" -> "messages";
                case "knowledge" -> "query";
                case "mcp" -> "arguments";
                default -> "bindings";
            };
            row.put("sourceRef", nodeId + "." + field);
            if (input.hasNonNull("operationId")) row.set("operationId", input.get("operationId"));
            for (String key : List.of("functionVersion", "apiRevision")) {
                if (config.has(key)) row.set(key, config.get(key));
            }
            return row;
        }

        // 同轮同名调用可能对应不同实例。仅上次失败时沿用调用号并递增尝试序号。
        private void assignCallId(Connection c, ObjectNode row, String type, String target, int round) throws SQLException {
            var last = Db.one(c, "SELECT doc FROM quality_calls WHERE parent_id=? AND json_extract(doc,'$.instancePath')=? "
                    + "AND json_extract(doc,'$.type')=? AND json_extract(doc,'$.targetId')=? AND json_extract(doc,'$.round')=? ORDER BY rowid DESC LIMIT 1",
                    run, row.path("instancePath").asText(), type, target, round);
            if (last != null) {
                var previous = Checks.decoded(last, "doc");
                if ("failed".equals(previous.path("status").asText())) {
                    row.set("callId", previous.get("callId"));
                    row.put("attempt", previous.path("attempt").asInt() + 1);
                    return;
                }
            }
            row.put("callId", id());
        }
    }

    private final class RecordedAttempt implements CallTrace.Attempt {
        private final ObjectNode row;
        private boolean done;

        private RecordedAttempt(ObjectNode row) {
            this.row = row;
        }

        @Override
        public void link(String externalId) {
            row.put("providerCallId", externalId);
        }

        @Override
        public void finish(JsonNode result, ApiError error) {
            if (done) return;
            boolean unknown = result != null && "unknown".equals(result.path("delivery").asText());
            boolean success = error == null && !unknown;
            String status = unknown ? "unknown" : success ? "succeeded" : "failed";
            row.put("status", status).put("endedAt", Db.stamp(Db.now())).put("selectedAttempt", success)
                    .put("reusable", success && result != null && !result.isNull());
            if (result != null) recordResult(result);
            if (error != null) row.set("error", error.data());
            db.tx(c -> {
                var old = require(c, "calls", row.path("id").asText());
                if ("dispatching".equals(old.path("status").asText())) save(c, "calls", row);
                return null;
            });
            done = true;
        }

        private void recordResult(JsonNode result) {
            row.set("result", result.deepCopy());
            for (JsonNode source : List.of(result, result.path("mapped"), result.path("response"), result.path("structuredContent"))) {
                JsonNode operation = source.path("operationId");
                if (operation.isValueNode() && !operation.asText("").isBlank()) {
                    row.set("operationId", operation);
                    return;
                }
            }
        }

        @Override
        public void close() {
            if (!done) finish(J.obj("delivery", "unknown"),
                    new ApiError(422, "DELIVERY_UNKNOWN", "没有收到可确认为成功的回执。"));
        }
    }

    public static void event(Connection c,String run,String kind)throws SQLException{
        boolean terminal=Set.of("run.succeeded","run.failed","run.cancelled").contains(kind);
        if(!terminal&&!Set.of("run.waiting_approval","edge.breakpoint_hit","run.queued").contains(kind))return;
        var request=get(c,"requests",run);
        if(request==null)return;
        var h=RunState.head(c,run);
        String state=h.path("status").asText();
        if(state.equals("queued")&&state.equals(request.path("status").asText()))return;
        request.put("status",state);
        if(terminal){
            request.set("terminalMs",h.get("terminal_ms"));
            request.set("outputs",h.hasNonNull("outputs_json")?Checks.decoded(h,"outputs_json"):J.arr());
            request.set("error",Checks.decoded(h,"error_json"));
            var session=require(c,"sessions",request.path("sessionKey").asText());
            if(run.equals(session.path("lastRunId").asText())){
                session.put("lastActivityMs",h.path("terminal_ms").asLong());
                save(c,"sessions",session);
            }
            for(var pending:Db.all(c,"SELECT doc FROM quality_calls WHERE parent_id=? AND state='dispatching'",run)){
                var attempt=(ObjectNode)Checks.decoded(pending,"doc");
                attempt.put("status","unknown").put("delivery","unknown").put("endedAt",Db.stamp(Db.now()));
                save(c,"calls",attempt);
            }
        }
        save(c,"requests",request);
        if(!"queued".equals(state))for(var step:RequestEvidence.steps(c,request,h))save(c,"steps",(ObjectNode)step);
        if(terminal)QualityJobs.enqueue(c,request);
    }
}

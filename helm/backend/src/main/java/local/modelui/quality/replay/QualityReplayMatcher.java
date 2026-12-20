package local.modelui.quality.replay;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CancellationException;
import java.util.function.Consumer;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import local.modelui.quality.data.QualityStore;
import local.modelui.quality.data.RecoveryData;
import local.modelui.quality.runtime.QualityRuntime;

import static local.modelui.quality.data.RecoveryData.conflict;
import static local.modelui.quality.data.RecoveryData.entity;

/** 管理一个回归案例的一侧。中断恢复使用本侧已提交的回执，历史复用只查原始请求。 */
final class QualityReplayMatcher {
    private static final long CANCEL_POLL_MS = 15;

    @FunctionalInterface
    interface Invoke {
        JsonNode call();
    }

    // 同一模型轮次内可以重复调用同一个工具，须按出现次序一一匹配。
    private record CallKey(String nodeId, String type, String targetId, int round) {}
    private record Match(String reason, JsonNode history) {}

    final QualityRuntime q;
    final ObjectNode batch;
    final ObjectNode side;
    final JsonNode history;
    final ArrayNode decisions = J.arr();

    private final Set<String> selectedNodes = new HashSet<>();
    private final Set<String> changedModelPolicies = new HashSet<>();
    private final Map<CallKey, Integer> occurrences = new HashMap<>();
    private final Map<String, String> instancePaths = new HashMap<>();
    private final ArrayNode savedDecisions;
    private long lastCheckMs;

    QualityReplayMatcher(QualityRuntime q, ObjectNode batch, ObjectNode side, JsonNode detail, JsonNode release) {
        this.q = q;
        this.batch = batch;
        this.side = side;
        this.history = detail;
        // 模型请求体不包含本地工具策略。仅请求体相同，不能证明旧答复通过了本次约束。
        String original = detail.path("request").path("releaseId").asText("");
        var current = release.path("profile").path("nodes");
        var prior = original.isEmpty() || original.equals(side.path("releaseId").asText()) ? current
                : q.db().read(c -> QualityStore.require(c,"releases",original).path("profile").path("nodes"));
        for (var node : release.path("graph").path("nodes")) {
            String id = node.path("id").asText();
            var before = prior.path(id);
            var after = current.path(id);
            if ((before.has("toolCallMode") || after.has("toolCallMode") || before.has("toolPolicy") || after.has("toolPolicy"))
                    && !before.equals(after)) changedModelPolicies.add(id);
            String flow = node.path("config").path("origin").path("workflowId").asText("");
            instancePaths.put(id, flow.isBlank() ? id : flow + "/" + id);
        }
        for (var node : batch.path("selectedNodes")) selectedNodes.add(nodeId(node));
        savedDecisions = q.db().read(c -> QualityStore.list(c, "decisions",
                side.path("agentId").asText(), side.path("id").asText()));
    }

    static String nodeId(JsonNode entry) {
        if (entry.isTextual()) return entry.asText();
        JsonNode path = entry.path("nodePath");
        if (path.isArray() && !path.isEmpty()) return path.path(path.size() - 1).asText();
        return entry.path("nodeId").asText("");
    }

    boolean cancelled() {
        if (Thread.currentThread().isInterrupted()) return true;
        if (Db.now() - lastCheckMs < CANCEL_POLL_MS) return false;
        lastCheckMs = Db.now();
        return q.db().read(c -> Db.one(c, "SELECT 1 FROM quality_batches WHERE id=? AND state='running'",
                batch.path("id").asText()) == null);
    }

    void check() {
        if (cancelled()) throw new CancellationException();
    }

    JsonNode call(String node, String type, String target, int round, JsonNode input, Invoke execute) {
        return call(node, type, target, round, input, null, execute);
    }

    JsonNode call(String node, String type, String target, int round, JsonNode input, ObjectNode evidence, Invoke execute) {
        return call(node, type, target, round, input, evidence, execute, result -> {});
    }

    JsonNode call(String node, String type, String target, int round, JsonNode input, ObjectNode evidence,
                  Invoke execute, Consumer<JsonNode> verify) {
        check();
        String inputMd5 = QualityStore.md5(input);
        int index = decisions.size();
        CallKey key = new CallKey(node, type, target, round);
        // 恢复的调用也占用一次序号，否则下一次同名调用会错取前一次的历史结果。
        int occurrence = occurrences.merge(key, 1, Integer::sum) - 1;
        if (index < savedDecisions.size()) {
            var saved = resume(savedDecisions.path(index), key, inputMd5);
            verify.accept(saved);
            return saved;
        }

        boolean selected = selectedNodes.contains(node);
        String path = instancePaths.getOrDefault(node, node);
        Match match = matchHistory(key, path, occurrence, selected, inputMd5);
        ObjectNode row = newDecision(key, path, occurrence, selected, inputMd5, input, match);
        JsonNode result;
        try {
            result = resolveResult(row, match, type, evidence, execute);
            if (result == null || result.isMissingNode()) {
                throw ApiError.invalid("调用缺少可以采用的返回。");
            }
            // 实际请求、复用和恢复使用同一校验。未通过回执检查的模型草稿不写入新决策。
            verify.accept(result);
            row.set("result", result);
            if ("mcp".equals(type) && !RecoveryData.toolSucceeded(result)) {
                throw new ApiError(422, "MCP_TOOL_ERROR", "工具回放返回错误或缺少有效内容。");
            }
        } catch (ApiError error) {
            if ("SIMULATION_INVALID".equals(error.data().path("code").asText())) {
                row.put("resultSource", "simulated");
            }
            row.put("status", "failed").set("error", error.data());
            persist(row);
            throw error;
        }
        persist(row);
        return result.deepCopy();
    }

    private JsonNode resume(JsonNode saved, CallKey key, String inputMd5) {
        if (!saved.path("nodeId").asText().equals(key.nodeId())
                || !saved.path("inputMd5").asText().equals(inputMd5)
                || !saved.path("targetId").asText().equals(key.targetId())
                || !saved.path("type").asText().equals(key.type())
                || saved.path("round").asInt() != key.round()) {
            throw conflict("上次中断留下的轨迹与本次上下文不符。");
        }

        // 失败也是一条回执。交给节点的降级策略处理，不能因进程重启再次派发。
        JsonNode priorError = saved.path("error");
        if ("failed".equals(saved.path("status").asText()) && priorError.hasNonNull("code")) {
            decisions.add(saved);
            var error = new ApiError(422, priorError.path("code").asText(), priorError.path("message").asText());
            priorError.properties().forEach(field -> error.detail(field.getKey(), field.getValue()));
            throw error;
        }
        if (!saved.has("result")) throw conflict("上次中断留下的轨迹缺少调用回执。");
        decisions.add(saved);
        return saved.get("result").deepCopy();
    }

    private Match matchHistory(CallKey key, String path, int occurrence, boolean selected, String inputMd5) {
        int seen = 0;
        for (var call : history.path("calls")) {
            if (!sameHistoricalCall(call, key, path)) continue;
            if (seen++ != occurrence) continue;
            // 即使强制重跑，也保留被替换的历史调用编号以供核对。
            if (selected) return new Match("selected", call);
            if (!reusable(call)) return new Match("missing", call);
            boolean unchanged = inputMd5.equals(call.path("inputMd5").asText())
                    && !("llm".equals(key.type()) && changedModelPolicies.contains(key.nodeId()));
            return new Match(unchanged ? "matched" : "changed", call);
        }
        return new Match(selected ? "selected" : "missing", null);
    }

    private boolean sameHistoricalCall(JsonNode call, CallKey key, String path) {
        return side.path("agentId").equals(call.path("agentId"))
                && side.path("originalRunId").equals(call.path("runId"))
                && path.equals(call.path("instancePath").asText())
                && key.nodeId().equals(call.path("nodeId").asText())
                && key.type().equals(call.path("type").asText())
                && key.targetId().equals(call.path("targetId").asText())
                && key.round() == call.path("round").asInt(1)
                && call.path("selectedAttempt").asBoolean(false);
    }

    private static boolean reusable(JsonNode call) {
        return call.hasNonNull("result") && call.hasNonNull("input") && call.hasNonNull("inputMd5")
                && call.path("reusable").asBoolean(false)
                && call.path("inputMd5").asText().equals(QualityStore.md5(call.get("input")))
                && "succeeded".equals(call.path("status").asText());
    }

    private ObjectNode newDecision(CallKey key, String path, int occurrence, boolean selected,
                                   String inputMd5, JsonNode input, Match match) {
        ObjectNode row = entity(batch.path("agentId").asText(), "callId", side.path("id").asText(), "succeeded");
        row.put("index", decisions.size());
        row.put("nodeId", key.nodeId()).put("type", key.type()).put("targetId", key.targetId()).put("round", key.round());
        row.put("selected", selected).put("inputMd5", inputMd5).put("reason", match.reason());
        row.put("instancePath", path).put("occurrence", occurrence);
        row.set("nodePath", J.arr(key.nodeId()));
        row.set("input", input);
        row.set("side", side.get("side"));
        JsonNode original = match.history();
        if (original != null) {
            row.set("historicalCallId", original.get("callId"));
            row.set("historicalInputMd5", original.get("inputMd5"));
            row.set("historicalInput", original.get("input"));
            row.set("historicalAttempt", original.get("attempt"));
        }
        return row;
    }

    private static JsonNode resolveResult(ObjectNode row, Match match, String type, ObjectNode evidence, Invoke execute) {
        if ("matched".equals(match.reason())) {
            row.put("resultSource", "history");
            return match.history().get("result").deepCopy();
        }
        // 只有重新派发的调用才能带上当前版本的工具定义。
        row.put("resultSource", "executed");
        if (evidence != null) row.set("toolEvidence", evidence);
        JsonNode result = execute.call();
        boolean tool = "api".equals(type) || "mcp".equals(type);
        if (tool && result != null && result.isObject() && result.has("_replaySource")) {
            row.put("resultSource", result.path("_replaySource").asText());
            row.set("simulationReceipt", result.get("_simulationReceipt"));
            return result.get("data");
        }
        return result;
    }

    private void persist(ObjectNode row) {
        q.db().tx(c -> {
            RecoveryData.requireContent(QualityStore.require(c, "cases", side.path("id").asText()));
            return QualityStore.save(c, "decisions", row);
        });
        decisions.add(row);
        lastCheckMs = 0;
        check();
    }
}

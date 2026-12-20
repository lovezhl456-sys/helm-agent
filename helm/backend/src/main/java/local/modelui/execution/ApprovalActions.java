package local.modelui.execution;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import local.modelui.access.QualityEvidencePolicy;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.core.WorkflowDefaults;
import local.modelui.integration.http.HttpAssetsDefinition;
import local.modelui.integration.http.definition.HttpVersions;
import local.modelui.persistence.Db;
import local.modelui.workflow.GraphOps;
import local.modelui.workflow.NodeFields;
import local.modelui.workflow.SourceValidation;

/** 人工审批只授权当时可核对的 HTTP 写动作。沿已走连线找最近的审批，其他分支的批准不能替代。 */
public final class ApprovalActions {
    record Preview(String prompt, ObjectNode seals) {}
    private ApprovalActions() {}

    // 正向枚举下一次人工确认前可能到达的写动作，反向只追踪本次实际经过的审批。
    private static List<JsonNode> reachable(NodeExecution e, Set<String> taken) {
        boolean forward = taken == null;
        Map<String, JsonNode> nodes = new HashMap<>();
        Map<String, List<String>> adjacent = new HashMap<>();
        for (var n : e.graph().path("nodes")) nodes.put(n.path("id").asText(), n);
        for (var edge : e.graph().path("edges")) {
            if (!forward && !taken.contains(edge.path("id").asText())) continue;
            String from = edge.path("from").asText(), to = edge.path("to").asText();
            adjacent.computeIfAbsent(forward ? from : to, k -> new ArrayList<>()).add(forward ? to : from);
        }
        List<JsonNode> result = new ArrayList<>();
        Set<String> visited = new HashSet<>();
        Deque<String> queue = new ArrayDeque<>();
        queue.add(e.id());
        while (!queue.isEmpty()) {
            for (String key : adjacent.getOrDefault(queue.removeFirst(), List.of())) {
                if (!visited.add(key)) continue;
                var node = nodes.get(key);
                String type = node.path("type").asText();
                if ("human".equals(type)) {
                    if (!forward) result.add(node);
                    continue;
                }
                if (forward && "api".equals(type)) result.add(node);
                queue.add(key);
            }
        }
        return result;
    }

    private static JsonNode definition(Connection c, JsonNode node) throws SQLException {
        var config = node.path("config");
        return HttpVersions.version(c, config.path("apiId").asText(), config.path("apiRevision").asLong()).def();
    }

    private static boolean readOnly(JsonNode def) {
        return Set.of("GET", "HEAD").contains(def.path("method").asText());
    }

    private static String digest(JsonNode target, JsonNode def, ObjectNode params) {
        return J.hash(J.arr("approval-action-v1", target.get("id"), def.get("id"), def.get("revision"),
                def.get("method"), def.get("url"), def.get("inputs"), target.path("config").get("bindings"), params));
    }

    private static String display(JsonNode def, ObjectNode params) {
        var shown = QualityEvidencePolicy.safe(params);
        for (var field : def.path("inputs")) {
            String name = field.path("name").asText();
            if (shown.has(name) && ("header".equals(field.path("in").asText())
                    || HttpAssetsDefinition.sensitive(name) || HttpAssetsDefinition.sensitive(field.path("target").asText())))
                shown.put(name, "[隐藏]");
        }
        return J.json(shown);
    }

    static Preview prepare(Connection c, NodeExecution approval, String prompt, Map<String, JsonNode> values)
            throws SQLException {
        var seals = J.obj();
        var summary = new StringBuilder(prompt);
        for (var node : reachable(approval, null)) {
            var def = definition(c, node);
            if (readOnly(def)) continue;
            String id = node.path("id").asText();
            summary.append("\n待核对写入 · ").append(def.path("name").asText()).append(" · ")
                    .append(def.path("method").asText()).append(" · 修订 ").append(def.path("revision").asText()).append(" ");
            var before = approval.input().deepCopy().put("approved", true);
            // 审批模板自身未必引用该祖先，按目标接口所需的字段补齐本次已经产生的值。
            var sources = before.putObject("nodes");
            for (var ref : SourceValidation.references(node)) {
                String[] path = ref.path().split("\\.", 3);
                if (path.length >= 3 && values.containsKey(path[1])) sources.set(path[1], values.get(path[1]));
            }
            try {
                var params = NodeFields.bind(node.path("config").path("bindings"), before);
                seals.put(id, digest(node, def, params));
                summary.append(display(def, params));
            } catch (ApiError error) {
                if (!"FIELD_VALUE_INVALID".equals(error.code)) throw error;
                // 尚未选中的路径可以不执行。真正选到时必须有一致的审批摘要。
                seals.putNull(id);
                summary.append("参数尚未确定，本次不能授权。请将确认节点移到参数确定后。");
            }
            if (summary.length() > GraphOps.RECORD_MAX)
                throw new ApiError(422, "APPROVAL_PREVIEW_LIMIT", "待确认的写入参数过多，请拆分确认节点。");
        }
        return new Preview(summary.toString(), seals);
    }

    public static void verify(Db db, NodeExecution execution, Map<String, JsonNode> values, Set<String> taken) {
        var approvals = reachable(execution, taken);
        if (approvals.isEmpty()) return;
        var def = db.read(c -> definition(c, execution.node()));
        if (readOnly(def)) return;
        var params = NodeFields.bind(execution.node().path("config").path("bindings"), execution.input());
        String actual = digest(execution.node(), def, params);
        for (var approval : approvals) {
            String key = approval.path("id").asText();
            var receipt = values.get(key);
            if (receipt == null || !receipt.path("approved").asBoolean()
                    || !actual.equals(receipt.path(WorkflowDefaults.APPROVED_ACTIONS).path(execution.id()).asText()))
                throw new ApiError(422, "APPROVAL_ACTION_CHANGED",
                        "待写入的动作或参数与审批记录不一致，未发送请求。请在参数确定后重新确认。")
                        .node(execution.id()).detail("approvalNodeId", approval.get("id"));
        }
    }
}

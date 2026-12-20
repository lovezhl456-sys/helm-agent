package local.modelui.workflow;

import com.fasterxml.jackson.databind.JsonNode;
import java.io.IOException;
import java.io.InputStream;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.core.WorkflowDefaults;
import local.modelui.persistence.Db;

/** 管理通用工作流的内置定义、执行约束和主图前置区域的编辑校验。 */
public final class GeneralWorkflows {
    private static final String JOIN = WorkflowDefaults.JOIN;
    private static final String REWRITE_ID = WorkflowDefaults.REWRITE;
    static final String EMOTION_ID = "ae000011-0000-4000-8000-000000000002";
    private static final Set<String> NODE_TYPES = Set.of("start", "end", "llm", "branch", "classify", "merge", "prompt", "text", "variable");

    private GeneralWorkflows() {}

    public static boolean isGeneral(JsonNode graph) {
        return "general".equals(graph.path("workflowType").asText());
    }

    public static boolean builtIn(String id) {
        return REWRITE_ID.equals(id) || EMOTION_ID.equals(id);
    }

    static boolean bound(Connection c, String id) throws SQLException {
        return Db.one(c, "SELECT 1 FROM agents a, json_each(a.config,'$.preprocessors') p WHERE p.value=? LIMIT 1", id) != null;
    }

    public static void ensure(Connection c) throws SQLException {
        seed(c, REWRITE_ID, "general-rewrite.json");
        seed(c, EMOTION_ID, "general-emotion.json");
    }

    private static void seed(Connection c, String id, String resource) throws SQLException {
        if (Db.one(c, "SELECT id FROM workflows WHERE id=?", id) != null) return;
        if (c.isReadOnly()) throw new ApiError(503, "GENERAL_NOT_INSTALLED",
                "原库尚未创建内置通用工作流。当前为只读核验，未生成新图。");
        try (InputStream input = GeneralWorkflows.class.getResourceAsStream("/nodes/" + resource)) {
            if (input == null) throw new IllegalStateException("缺少内置通用工作流 " + resource);
            var graph = Workflows.draft(J.readTree(input));
            requireExecutable(GraphOps.parse(graph));
            Workflows.saveGenerated(c, id, graph, null);
        } catch (IOException error) {
            throw new IllegalStateException("无法载入内置通用工作流 " + resource, error);
        }
    }

    public static ApiError invalid(String text) {
        return new ApiError(422, "GENERAL_WORKFLOW_INVALID", text);
    }

    static void checkDraft(JsonNode graph) {
        for (JsonNode node : graph.path("nodes")) {
            String type = node.path("type").asText();
            String id = node.path("id").asText();
            JsonNode config = node.path("config");
            if (!NODE_TYPES.contains(type) || !config.path("mcpTools").isEmpty() || config.has("origin")
                    || config.has("systemKey") || config.has("requiredSystemKeys")) {
                throw invalid("通用前置工作流只可使用无外部操作的计算、模型和流程控制节点。").node(id);
            }
            if ("variable".equals(type) && Set.of("session", "message").contains(config.path("scope").asText())) {
                throw invalid("通用前置工作流不可写入会话变量或消息变量。").node(id);
            }
        }
        for (JsonNode edge : graph.path("edges")) {
            if (edge.has("route") || edge.has("breakpoint")) {
                throw invalid("通用前置工作流用条件节点分支，每条分支都须到达同一个结束节点。");
            }
        }
    }

    public static JsonNode requireSource(Connection c, String id) throws SQLException {
        var source = Checks.decoded(Workflows.current(c, id), "graph_json");
        if (!isGeneral(source)) throw invalid("请在前置工作流中选择通用类型的工作流：" + id);
        var graph = GraphOps.parse(source);
        requireExecutable(graph);
        return graph;
    }

    static void requireExecutable(JsonNode graph) {
        checkDraft(graph);
        var inputs = new HashSet<String>();
        var ports = new HashMap<String, Set<String>>();
        for (JsonNode edge : graph.path("edges")) {
            inputs.add(edge.path("to").asText());
            ports.computeIfAbsent(edge.path("from").asText(), k -> new HashSet<>()).add(edge.path("port").asText());
        }
        int ends = 0;
        for (JsonNode node : graph.path("nodes")) {
            String id = node.path("id").asText(), type = node.path("type").asText();
            if ("end".equals(type)) ends++;
            Set<String> out = ports.getOrDefault(id, Set.of());
            boolean complete = switch (type) {
                case "end" -> true;
                case "branch" -> out.containsAll(Set.of("yes", "no"));
                default -> out.contains("next");
            };
            if (!complete || (!"start".equals(type) && !inputs.contains(id))) {
                throw invalid("通用前置工作流的每一个节点和条件出口都须连接到开始和结束。").node(id);
            }
        }
        if (ends != 1) throw invalid("通用前置工作流须有且仅有一个结束节点。");
    }

    static void checkManagedPrefix(Connection c, String workflow, JsonNode graph) throws SQLException {
        var bound = Db.one(c, "SELECT a.config,b.graph_json AS baseline FROM agents a "
                + "LEFT JOIN agent_graph_bases b ON b.workflow_id=a.workflow_id WHERE a.workflow_id=?", workflow);
        if (bound == null) return;
        var selected = Checks.decoded(bound, "config").path("preprocessors");
        if (selected.isEmpty()) return;
        if (!bound.hasNonNull("baseline")) {
            throw new ApiError(422, "AGENT_TEMPLATE_INVALID", "Agent 缺少前置流程生成基线，请先同步主图。");
        }
        checkPrefix(graph, Checks.decoded(bound, "baseline"), selected);
    }

    public static void checkPrefix(JsonNode actual, JsonNode baseline, JsonNode selected) {
        if (selected.isEmpty()) return;
        var managed = new HashSet<String>();
        selected.forEach(id -> managed.add(id.asText()));
        var before = nodesById(baseline, managed);
        var after = nodesById(actual, managed);
        if (!before.keySet().equals(after.keySet()) || !before.containsKey(JOIN)) throw prefixChanged();
        for (String id : before.keySet()) {
            JsonNode a = after.get(id), b = before.get(id);
            // 反序列化与图归一化可用不同的整数节点类型表示同一个修订号。
            boolean start = "start".equals(b.path("type").asText());
            if (!a.path("type").equals(b.path("type")) || !start && !J.hash(a.path("config")).equals(J.hash(b.path("config")))) {
                throw prefixChanged();
            }
        }
        if (!edgesAtPrefix(actual, after.keySet()).equals(edgesAtPrefix(baseline, before.keySet()))) throw prefixChanged();
    }

    private static Map<String, JsonNode> nodesById(JsonNode graph, Set<String> workflows) {
        var out = new HashMap<String, JsonNode>();
        for (JsonNode node : graph.path("nodes")) {
            String id = node.path("id").asText();
            if (JOIN.equals(id) || "start".equals(node.path("type").asText())
                    || workflows.contains(node.path("config").path("origin").path("workflowId").asText())) out.put(id, node);
        }
        return out;
    }

    private static Map<String, String> edgesAtPrefix(JsonNode graph, Set<String> nodes) {
        var out = new HashMap<String, String>();
        for (JsonNode edge : graph.path("edges")) {
            if (nodes.contains(edge.path("from").asText()) || nodes.contains(edge.path("to").asText())) {
                JsonNode semantics = J.arr(edge.path("from"), edge.path("to"), edge.path("port"), edge.path("route"), edge.path("breakpoint"));
                out.put(edge.path("id").asText(), J.hash(semantics));
            }
        }
        return out;
    }

    private static ApiError prefixChanged() {
        return invalid("请在通用工作流或 Agent 前置选项中编辑前置流程，再同步主图。");
    }
}

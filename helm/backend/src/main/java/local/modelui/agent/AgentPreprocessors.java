package local.modelui.agent;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.HashSet;
import java.util.Set;
import local.modelui.core.J;
import local.modelui.core.WorkflowDefaults;
import local.modelui.workflow.GeneralWorkflows;

/** 将 Agent 选中的通用流程并行接到主图入口，保留未升级来源的快照。 */
final class AgentPreprocessors {
    private static final String JOIN = WorkflowDefaults.JOIN;
    private static final String PARALLEL_GROUP = "agent_general";

    private AgentPreprocessors() {}

    static void prepend(Connection c, ObjectNode graph, JsonNode config,
                        Set<String> ancestry, AgentSources frozen) throws SQLException {
        if (config.path("preprocessors").isEmpty()) return;
        ArrayNode nodes = (ArrayNode) graph.path("nodes"), edges = (ArrayNode) graph.path("edges");
        JsonNode start = null;
        for (JsonNode node : nodes) {
            if (JOIN.equals(node.path("id").asText())) throw GeneralWorkflows.invalid("Agent 主图包含通用前置汇合节点的保留编号。");
            if ("start".equals(node.path("type").asText())) start = node;
        }
        if (start == null) throw GeneralWorkflows.invalid("Agent 主图缺少开始节点。");
        String startId = start.path("id").asText();
        int firstPrepNode = nodes.size(), firstPrepEdge = edges.size();
        for (JsonNode edge : edges) {
            if (startId.equals(edge.path("from").asText())) ((ObjectNode) edge).put("from", JOIN);
        }
        double startX = start.path("x").asDouble();
        double x = startX + 220, y = start.path("y").asDouble(), barrierX = x;
        var keys = J.arr();
        var registered = new HashSet<String>();
        for (JsonNode selected : config.path("preprocessors")) {
            String id = selected.asText();
            String output = frozen.outputKey(c, id);
            if (!registered.add(output)) throw GeneralWorkflows.invalid("Agent 前置工作流有重复的系统变量键：" + output);
            keys.add(output);
            String namespace = AgentTemplate.prefix(id);
            int before = nodes.size();
            String[] expanded = frozen.restore(graph, id, namespace, x, y, "{{question}}");
            if (expanded == null) {
                expanded = AgentTemplate.expandGeneral(c, graph, id, namespace, x, y, ancestry);
            }
            for (int i = before; i < nodes.size(); i++) {
                JsonNode child = nodes.get(i);
                ObjectNode fields = (ObjectNode) child.path("config");
                fields.put("parallelGroup", PARALLEL_GROUP);
                if ("llm".equals(child.path("type").asText())) {
                    fields.put("agentRole", "answer");
                    if (fields.path("modelId").asText().isBlank() && !config.path("modelId").asText().isBlank()) {
                        fields.set("modelId", config.get("modelId"));
                    }
                }
                if (expanded[1].equals(child.path("id").asText())) fields.put("systemKey", output);
                barrierX = Math.max(barrierX, child.path("x").asDouble() + 220);
                y = Math.max(y, child.path("y").asDouble());
            }
            y += 180;
            edges.add(edge(namespace + "pre_in", startId, expanded[0]));
            edges.add(edge(namespace + "pre_out", expanded[1], JOIN));
        }
        // 把前置节点放在原入口左侧，原位置作为汇合接回点。场景节点及已有连线走线不动。
        double offset = startX - barrierX;
        ((ObjectNode) start).put("x", startX + offset);
        for (int i = firstPrepNode; i < nodes.size(); i++) {
            ObjectNode node = (ObjectNode) nodes.get(i);
            node.put("x", node.path("x").asDouble() + offset);
        }
        for (int i = firstPrepEdge; i < edges.size(); i++) {
            for (JsonNode point : edges.get(i).path("points")) ((ObjectNode) point).put("x", point.path("x").asDouble() + offset);
        }
        nodes.add(J.obj("id", JOIN, "type", "prompt", "name", "汇合通用工作流", "x", startX, "y", start.path("y"),
                "config", J.obj("template", "{{question}}", "requiredSystemKeys", keys)));
    }

    private static ObjectNode edge(String id, String from, String to) {
        return J.obj("id", id, "from", from, "to", to, "port", "next");
    }
}

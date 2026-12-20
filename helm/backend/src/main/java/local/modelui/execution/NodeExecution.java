package local.modelui.execution;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.List;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.workflow.AgentScopes;
import local.modelui.workflow.GraphOps;

/** 实时和回放对同一个输入使用相同的检查、降级及结束答复。 */
public record NodeExecution(JsonNode graph, ObjectNode node, ObjectNode input, List<JsonNode> parts,
                     String question, int ordinal, ReceiptLock receipt) {
    String id() {
        return node.path("id").asText();
    }

    public NodeFallback.Action carry(java.util.Set<String> taken) {
        if (receipt!=null) {
            var direct=receipt.deliver(this,taken);
            if (direct!=null) return direct;
        }
        return NodeFallback.carry(graph, node, input, parts, question, ordinal);
    }

    public NodeFallback.Action checked(GraphOps.Step step) {
        NodeFallback.Action replacement = NodeFallback.check(graph, node, input, parts, question, ordinal, step);
        return replacement != null ? replacement : new NodeFallback.Action(step, false);
    }

    public NodeFallback.Action recover(ApiError error) {
        if ("STORE_UNAVAILABLE".equals(error.code) || "STATE_CONFLICT".equals(error.code)) throw error;
        NodeFallback.Action action = NodeFallback.recover(graph, node, input, parts, question, ordinal, error);
        if (receipt!=null && action!=null && action.terminal()) return null;
        if (action != null && "api".equals(node.path("type").asText())) {
            JsonNode receipt = error.data().get("apiCall");
            if (receipt != null) action.step().output().set("apiCall", receipt);
        }
        return action;
    }

    public JsonNode ownDiagnostic(NodeFallback.Action action) {
        JsonNode diagnostic = action.step().output().path("degradation");
        return id().equals(diagnostic.path("nodeId").asText()) ? diagnostic : null;
    }

    public String note(NodeFallback.Action action) {
        String note = AgentScopes.mergeNote(graph, parts, action.step().note());
        return ownDiagnostic(action) != null && !note.startsWith("异常降级") ? "异常降级 · " + note : note;
    }

    public ObjectNode reply(NodeFallback.Action action) {
        ObjectNode output = action.step().output();
        return J.obj("id", id(), "name", node.get("name"), "text", output.get("text"),
                "degradation", output.get("degradation"), "terminal", true);
    }
}

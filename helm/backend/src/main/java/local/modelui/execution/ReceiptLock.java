package local.modelui.execution;

import com.fasterxml.jackson.databind.JsonNode;
import java.util.Map;
import java.util.Set;
import local.modelui.core.ApiError;
import local.modelui.workflow.GraphOps;
import local.modelui.workflow.NodeFields;

/** 只认本次执行已成功的回执步骤。模型、模板和会话变量无法自行设置或清除锁。 */
public final class ReceiptLock {
    private final String source;
    private final String text;

    private ReceiptLock(String source,String text) {
        this.source=source;
        this.text=text;
    }

    static boolean enabled(JsonNode profile,String id) {
        return profile.path("nodes").path(id).path("toolPolicy").path("lockReply").asBoolean();
    }

    private static ApiError conflict() {
        return new ApiError(422,"MCP_REPLY_CONFLICT","本轮已锁定业务回执，不能再要求另一笔答复工具或输出相互冲突的结果。");
    }

    // 断点放行和重启也从已提交的节点恢复，不从当前画布、其他会话或模型草稿取值。
    public static ReceiptLock current(JsonNode profile,Map<String,JsonNode> values) {
        ReceiptLock lock=null;
        for (var entry:profile.path("nodes").properties()) {
            String id=entry.getKey();
            if (!values.containsKey(id) || !entry.getValue().path("toolPolicy").path("lockReply").asBoolean()) continue;
            var value=values.get(id).path("text");
            if (lock!=null || !value.isTextual() || GraphOps.trim(value.textValue()).isEmpty()) throw conflict();
            lock=new ReceiptLock(id,GraphOps.trim(value.textValue()));
        }
        return lock;
    }

    NodeFallback.Action deliver(NodeExecution execution,Set<String> taken) {
        var node=execution.node();
        var cfg=node.path("config");
        String type=node.path("type").asText();
        if (cfg.path("toolPolicy").path("lockReply").asBoolean()) throw conflict();
        boolean answer="llm".equals(type) && "answer".equals(cfg.path("agentRole").asText());
        boolean terminal="end".equals(type) || "flowOutput".equals(type);
        if (!answer && !terminal) return null;
        if (!NodeFields.ancestors(node,execution.graph(),taken).contains(source)) return null;
        if (answer && (cfg.has("toolPolicy") || cfg.has("requiredTool") || !"plain".equals(cfg.path("format").asText())))
            throw conflict();
        // 保留变量、连线及审批流程。仅用已核对的内容代替答复生成与结束模板。
        var out=execution.input().deepCopy();
        out.remove("endValue");
        out.remove("conversation");
        out.put("text",text);
        if ("flowOutput".equals(type) && cfg.path("origin").has("nodeId"))
            out.set("flowTerminal",cfg.path("origin").get("nodeId"));
        return new NodeFallback.Action(new GraphOps.Step(out,"next","沿用已核对的业务回执"),false);
    }

    public static void verify(JsonNode profile,Map<String,JsonNode> values,JsonNode outputs) {
        var lock=current(profile,values);
        if (lock!=null && (outputs.size()!=1 || !lock.text.equals(outputs.path(0).path("text").textValue())
                || outputs.path(0).has("value"))) throw conflict();
    }
}

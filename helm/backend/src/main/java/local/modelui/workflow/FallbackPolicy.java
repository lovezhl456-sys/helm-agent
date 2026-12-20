package local.modelui.workflow;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.Set;
import local.modelui.core.ApiError;
import local.modelui.core.J;

/** 保存工作流时校验异常策略，执行端以相同的节点范围判断是否允许降级。 */
public final class FallbackPolicy {
    private FallbackPolicy() {}

    private static final Set<String> EDITABLE = Set.of("llm", "function", "api", "knowledge", "recall",
            "prompt", "text", "tool", "variable", "branch", "merge", "classify", "end", "flowOutput");

    public static boolean editable(String type) {
        return EDITABLE.contains(type);
    }

    static ObjectNode validate(String type, ObjectNode config, JsonNode raw, String path, String id) {
        if (!editable(type) || !raw.isObject())
            throw policyError("此节点不支持这项异常处理配置。", path, id);
        String mode = raw.path("mode").asText("");
        switch (mode) {
            case "auto", "stop" -> {
                if (raw.size() == 1) return J.obj("mode", mode);
            }
            case "reply" -> {
                JsonNode text = raw.path("text");
                if (raw.size() != 2 || !text.isTextual() || GraphOps.trim(text.asText()).isEmpty() || text.asText().length() > 2000)
                    throw policyError("结束语应为 1 到 2000 字的非空文本。", path + ".text", id);
                return J.obj("mode", mode, "text", text);
            }
            case "value" -> {
                if (!"llm".equals(type) || !config.path("mcpTools").isEmpty())
                    throw policyError("只有未调用工具的模型节点可以配置替代输出。", path, id);
                JsonNode value = raw.get("value");
                if (raw.size() != 2 || value == null)
                    throw policyError("请填写替代输出。", path + ".value", id);
                String format = config.path("format").asText();
                if (!"structured".equals(format) && (!value.isTextual() || GraphOps.trim(value.asText()).isEmpty()))
                    throw policyError("此模型节点需要非空文本作为替代输出。", path + ".value", id);
                if (GraphOps.bytes(GraphOps.asText(value)) > GraphOps.TEXT_MAX)
                    throw policyError("替代输出超过 64 KiB。", path + ".value", id);
                try {
                    if ("structured".equals(format)) NodeFields.validate(config.path("outputSchema"), value, path + ".value");
                    else value = J.tree(ModelOutput.formattedText(value.textValue(), format));
                } catch (ApiError mismatch) {
                    throw policyError("替代输出不符合当前模型格式。" + mismatch.getMessage(),
                            mismatch.data().path("path").asText(path + ".value"), id);
                }
                return J.obj("mode", mode, "value", value.deepCopy());
            }
            default -> { }
        }
        throw policyError("请检查异常处理方式及对应字段。", path, id);
    }

    private static ApiError policyError(String message, String path, String id) {
        return new ApiError(422, "NODE_FALLBACK_INVALID", message).node(id).at(path);
    }
}

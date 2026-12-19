package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import dev.toolcall.compat.ArgumentChecks;
import dev.toolcall.compat.ToolCallStream;

/** 每个工作流模型节点独立记录已成功的调用。切换模型不能重置本次执行的要求。 */
final class McpToolPolicy {
    private final JsonNode policy;
    private final boolean receipt;
    private boolean called;
    private String expected;

    McpToolPolicy(JsonNode frozen) {
        policy = frozen;
        receipt = "receipt".equals(policy.path("mode").asText());
    }

    static void describe(JsonNode binding, ObjectNode item) {
        var frozen = binding.path("toolPolicy");
        if (!frozen.isObject()) return;
        item.put("toolPolicy", frozen.path("mode").asText());
        if (frozen.has("batchSize")) item.put("toolBatchSize", frozen.path("batchSize").intValue());
    }

    static void checkSchema(JsonNode schema) {
        try {
            ArgumentChecks.checkDispatchSchema(schema);
        } catch (ToolCallStream.Failure invalid) {
            throw unsupportedSchema();
        }
    }

    private static ApiError unsupportedSchema() {
        return new ApiError(422, "MCP_SCHEMA_UNSUPPORTED", "无法完整校验所选工具的输入约束，请检查工具定义。");
    }

    JsonNode arguments(String raw, JsonNode schema, String invalidMessage) {
        try {
            return policy.isObject() ? ArgumentChecks.validateForDispatch(raw, schema) : ArgumentChecks.validate(raw, schema);
        } catch (ToolCallStream.Failure invalid) {
            if (policy.isObject() && (invalid.code() == ToolCallStream.Code.UNSUPPORTED_SCHEMA
                    || invalid.code() == ToolCallStream.Code.LIMIT)) throw unsupportedSchema();
            throw new ApiError(422, "MCP_ARGUMENTS", invalidMessage);
        }
    }

    void checkReply(ProvidersModel.Reply reply) {
        if (!policy.isObject()) return;
        if (reply.toolMessage() != null) {
            checkCount(reply.toolMessage().path("tool_calls").size());
            return;
        }
        if (reply.error() instanceof ModelToolAdapter.Review candidate) checkCount(candidate.candidates.size());
        if (reply.error() != null) {
            reply.receipt().putNull("responseText");
            return;
        }
        if (!called) throw new ApiError(422, "MCP_CALL_REQUIRED", "本节点要求至少一次成功的工具调用，模型直接返回了答复。");
        if (receipt && !expected.equals(GraphOps.trim(reply.text())))
            throw new ApiError(422, "MCP_RECEIPT_MISMATCH", "模型答复与指定的工具回执字段不一致。");
    }

    private void checkCount(int count) {
        if (receipt && (called || count != 1))
            throw new ApiError(422, "MCP_CALL_LIMIT", "核对回执只允许调用一次工具，本批调用未派发。");
        if (policy.has("batchSize") && (called || count != policy.path("batchSize").intValue()))
            throw new ApiError(422, "MCP_CALL_LIMIT", "只允许一批指定次数的工具调用，本批调用未派发。");
    }

    void succeeded(JsonNode result) {
        if (receipt) {
            String path = policy.path("valuePath").textValue();
            if (path.startsWith("/content/")) {
                var item = result.at(path.substring(0, path.lastIndexOf('/')));
                if (!"text".equals(item.path("type").textValue()) || !item.path("text").isTextual()) throw invalidReceipt();
            }
            if ((path.startsWith("/structuredContent/") || policy.has("statusPath"))
                    && !result.path("structuredContent").isObject()) throw invalidReceipt();
            var value = result.at(path);
            if (!receiptValue(value)) throw invalidReceipt();
            expected = GraphOps.trim(value.asText());
            if (expected.isEmpty()) throw invalidReceipt();
            if (policy.has("statusPath")) {
                var status = result.at(policy.path("statusPath").textValue());
                if (!(status.isBoolean() || receiptValue(status))
                        || !policy.path("expectedStatus").textValue().equals(status.asText()))
                    throw invalidReceipt();
            }
        }
        called = true;
    }

    private static boolean receiptValue(JsonNode field) {
        return field.isTextual() || field.isIntegralNumber()
                || field.isFloatingPointNumber() && Double.isFinite(field.doubleValue());
    }

    private static ApiError invalidReceipt() {
        return new ApiError(422, "MCP_RECEIPT_INVALID", "工具回执缺少有效字段或状态不符，已停止后续模型请求。");
    }
}

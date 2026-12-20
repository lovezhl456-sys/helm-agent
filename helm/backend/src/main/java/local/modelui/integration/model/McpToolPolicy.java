package local.modelui.integration.model;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import dev.toolcall.compat.ArgumentChecks;
import dev.toolcall.compat.ToolCallStream;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.workflow.GraphOps;
import local.modelui.workflow.NodeFields;

/** 每个工作流模型节点独立记录已成功的调用。切换模型不能重置本次执行的要求。 */
public final class McpToolPolicy {
    private final JsonNode policy;
    private final boolean receipt;
    private boolean called;
    private String expected;

    public McpToolPolicy(JsonNode frozen) {
        policy = frozen;
        receipt = "receipt".equals(policy.path("mode").asText());
    }
    public boolean uniqueReceipt() { return receipt || protectsWrites(); }
    public boolean protectsWrites() { return policy.has("operation"); }

    public static void describe(JsonNode binding, ObjectNode item) {
        if (binding.has("backupTriggers")) item.set("backupTriggers",binding.get("backupTriggers").deepCopy());
        if (binding.has("allowFencedExamples")) item.put("allowFencedExamples",true);
        var frozen = binding.path("toolPolicy");
        if (!frozen.isObject()) return;
        item.put("toolPolicy", frozen.path("mode").asText());
        if (frozen.has("batchSize")) item.put("toolBatchSize", frozen.path("batchSize").intValue());
        if (frozen.has("match")) item.put("matchCount",frozen.path("match").size());
        if (frozen.has("objects")) item.put("hasObjects",true);
        if (frozen.has("authorization")) item.put("hasAuthorization",true);
        if (frozen.has("operation")) item.put("hasOperation",true);
        if (frozen.has("lockReply")) item.put("lockReply",true);
    }

    public static void checkSchema(JsonNode schema) {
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

    JsonNode callArguments(String raw, JsonNode schema) {
        return arguments(raw,schema,"工具参数不是完整对象，或不符合所选工具的输入约束。");
    }

    JsonNode replayArguments(String raw, JsonNode schema) {
        // 旧回放把字段校验失败记录在对应的工具决策中，以便复核未派发的原因。
        var args=J.parse(raw);
        if (!args.isObject()) throw ApiError.invalid("工具入参应为对象。");
        return args;
    }

    // 没有声明执行要求的历史评测沿用原字段校验。启用时按同一工具契约校验沙箱和证据。
    public void checkReplayArguments(JsonNode args, JsonNode schema) {
        if (policy.isObject()) arguments(J.json(args),schema,"回放参数不符合工具输入约束。");
        else NodeFields.validate(schema,args,"$");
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
        if (policy.has("operation") && !policy.has("objects") && (called || count != 1))
            throw new ApiError(422,"MCP_CALL_LIMIT","单个业务键只允许一次调用，本批未派发。");
        if (policy.has("objects") && called)
            throw new ApiError(422,"MCP_CALL_LIMIT","按对象核对只允许一批调用，本批未派发。");
        if (receipt && (called || count != 1))
            throw new ApiError(422, "MCP_CALL_LIMIT", "核对回执只允许调用一次工具，本批调用未派发。");
        if (policy.has("batchSize") && (called || count != policy.path("batchSize").intValue()))
            throw new ApiError(422, "MCP_CALL_LIMIT", "只允许一批指定次数的工具调用，本批调用未派发。");
    }

    public void succeeded(JsonNode result) {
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

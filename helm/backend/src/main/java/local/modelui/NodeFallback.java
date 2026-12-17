package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.ArrayDeque;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/** 节点错误的业务处理与运行调度分开，调试、线上会话和质量回放共用同一契约。 */
final class NodeFallback {
    record Action(GraphOps.Step step, boolean terminal) {}

    private static final Set<String> EDITABLE = Set.of("llm", "function", "api", "knowledge", "recall",
            "prompt", "text", "tool", "variable", "branch", "merge", "classify", "end", "flowOutput");
    private static final Set<String> FLOW_BOUNDARIES = Set.of("flowInput", "flowReturn", "converge");
    private static final Set<String> LABELS = Set.of("neutral", "positive", "anxious", "frustrated", "angry", "sad", "unknown");
    private static final Set<String> INTENSITIES = Set.of("low", "medium", "high", "unknown");
    private static final Set<String> BUILTIN_ERRORS = Set.of("MODEL_AUTH", "MODEL_REFUSAL", "MODEL_CONFIG_CHANGED",
            "MODEL_OPTION_UNSUPPORTED", "NODE_CONFIG_INVALID");
    private static final String CARRY = "_generalRecovery";
    private static final String CLARIFY = "这次没能确认您要办理的事项。请告诉我，您现在最想解决哪个问题？";
    private static final String UNCONFIRMED = "这次未能取得完整的处理结果。涉及提交、订单或费用时，请先在原服务渠道核对当前状态。";

    // 只处理节点运行中的数据和外调故障。取消、权限、调度状态、存储及回放证据错误保持原有语义。
    private static final Set<String> RECOVERABLE = Set.of(
            "FIELD_VALUE_INVALID", "TEMPLATE_FIELD_MISSING", "NODE_INPUT_MISSING", "DATA_LIMIT", "GENERAL_OUTPUT_INVALID", "GENERAL_OUTPUT_MISSING",
            "MODEL_RESPONSE_INVALID", "MODEL_TOOL_CANDIDATE", "MODEL_TOOL_PROTOCOL", "MODEL_FORMAT_INVALID", "MODEL_FINISH_REASON", "MODEL_RATE_LIMITED",
            "MODEL_HTTP_ERROR", "MODEL_OUTCOME_UNKNOWN", "MODEL_NOT_CONFIGURED",
            "FUNCTION_BINDING_INVALID", "FUNCTION_ERROR", "FUNCTION_BUSY", "FUNCTION_MEMORY", "FUNCTION_TIMEOUT",
            "FUNCTION_OUTPUT_INVALID", "FUNCTION_OUTPUT_LIMIT", "FUNCTION_RUNTIME_UNAVAILABLE", "FUNCTION_NOT_FOUND", "FUNCTION_VERSION_MISSING",
            "API_CONNECT_FAILED", "API_TRANSPORT_ERROR", "API_TIMEOUT", "API_OUTCOME_UNKNOWN", "API_FAILED",
            "API_HTTP_STATUS", "API_INPUT_INVALID", "API_INPUT_MISSING", "API_INPUT_TYPE", "API_NOT_FOUND",
            "API_OUTPUT_MISSING", "API_OUTPUT_TYPE", "API_RESPONSE_TOO_LARGE",
            "SEMANTIC_BUSY", "SEMANTIC_TIMEOUT", "SEMANTIC_UNAVAILABLE", "LIBRARY_NOT_FOUND",
            "MCP_ARGUMENTS", "MCP_CALL_INVALID", "MCP_HTTP", "MCP_LIMIT", "MCP_PROTOCOL", "MCP_RPC_ERROR",
            "MCP_TOOL_ERROR", "MCP_TRANSPORT");

    private NodeFallback() {}

    static ObjectNode policy(String type, ObjectNode config, JsonNode raw, String path, String id) {
        if (!EDITABLE.contains(type) || !raw.isObject())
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
                    else value = J.tree(ProvidersModel.formattedText(value.textValue(), format));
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

    private static boolean recoverable(JsonNode node, ApiError error) {
        JsonNode detail = error.data();
        int http = detail.path("upstreamStatus").asInt(detail.path("apiCall").path("status").asInt());
        if (http == 401 || http == 403) return false;
        String type = node.path("type").asText();
        return RECOVERABLE.contains(error.code)
                || "INVALID_REQUEST".equals(error.code) && ("knowledge".equals(type) || "recall".equals(type));
    }

    static Action recover(JsonNode graph, JsonNode node, ObjectNode input, List<JsonNode> parts,
                          String raw, int ordinal, ApiError error) {
        if (Thread.currentThread().isInterrupted()) return null;
        String builtin = builtin(graph, node);
        // 纯前置的计算规则或模型不可用时仍能返回原话或未知，不会重发请求或越过授权。
        if (!recoverable(node, error) && (builtin.isEmpty() || !BUILTIN_ERRORS.contains(error.code))) return null;
        if (!builtin.isEmpty())
            return general(node, input, raw, ordinal, builtin, diagnostic(node, error, mode(builtin), replacement(builtin, raw)), true);
        if ("GENERAL_OUTPUT_MISSING".equals(error.code) && node.path("config").has("requiredSystemKeys"))
            return repairBarrier(graph, node, input, raw, ordinal, error);
        JsonNode config = node.path("config"), policy = config.path("onError");
        String type = node.path("type").asText();
        if (!EDITABLE.contains(type) && !FLOW_BOUNDARIES.contains(type)) return null;
        switch (policy.path("mode").asText("auto")) {
            case "stop" -> { return null; }
            case "reply" -> { return reply(node, raw, error, policy.path("text").asText()); }
            case "value" -> { return modelValue(node, input, error, policy.get("value"), "value"); }
            default -> { }
        }
        if (!agent(graph)) return null;
        if (type.equals("recall") || type.equals("knowledge")) {
            var out = base(input);
            out.put("text", "").putArray("hits");
            if (type.equals("recall")) {
                out.put("hitCount", 0).put("knowledgeText", "");
                out.set("contentTags", config.path("contentTags").isArray() ? config.get("contentTags") : J.arr());
            } else {
                out.put("reference", "").putObject("knowledge");
            }
            out.set("degradation", diagnostic(node, error, "empty", J.arr()));
            return action(out, "next", "知识检索异常，使用空结果", false);
        }
        if ("intent".equals(config.path("agentRole").asText()) && !config.has("origin")) {
            JsonNode unknown = unknownIntent(config.path("outputSchema"));
            if (unknown != null && config.path("mcpTools").isEmpty() && safeDefault(graph, node.path("id").asText()))
                return modelValue(node, input, error, unknown, "intent");
            return reply(node, raw, error, CLARIFY);
        }
        return reply(node, raw, error, UNCONFIRMED);
    }

    private static boolean agent(JsonNode graph) {
        boolean hasIntent = false, hasRecall = false;
        for (JsonNode n : graph.path("nodes")) {
            var c = n.path("config");
            if (c.has("origin")) continue;
            String role = c.path("agentRole").asText();
            if ("intent".equals(role) && "llm".equals(n.path("type").asText())) hasIntent = true;
            if ("resources".equals(role) && "recall".equals(n.path("type").asText())) hasRecall = true;
        }
        return hasIntent && hasRecall;
    }

    private static JsonNode unknownIntent(JsonNode schema) {
        if (!"string".equals(schema.path("properties").path("intent").path("type").asText())) return null;
        ObjectNode value = J.obj("intent", "other");
        for (var key : schema.path("required")) {
            String name = key.asText();
            if (name.equals("intent")) continue;
            if (!"string".equals(schema.path("properties").path(name).path("type").asText())) return null;
            value.put(name, "unknown");
        }
        return value;
    }

    /** 原画布可能以原文规则抢先选边；意图故障时不能凭该规则进入业务动作。 */
    private static boolean safeDefault(JsonNode graph, String intent) {
        var queue = new ArrayDeque<String>();
        var seen = new HashSet<String>();
        queue.add(intent);
        boolean hasDefault = false;
        while (!queue.isEmpty()) {
            String id = queue.removeFirst();
            if (!seen.add(id)) continue;
            for (var n : graph.path("nodes")) {
                if (!id.equals(n.path("id").asText())) continue;
                if ("api".equals(n.path("type").asText()) || !n.path("config").path("mcpTools").isEmpty()) return false;
            }
            for (var edge : graph.path("edges")) {
                if (!id.equals(edge.path("from").asText())) continue;
                var route = edge.path("route");
                if ("rule".equals(route.path("kind").asText()) || "other".equals(route.path("intent").asText())) return false;
                if ("intent".equals(route.path("kind").asText())) continue;
                if ("default".equals(route.path("kind").asText())) hasDefault = true;
                queue.addLast(edge.path("to").asText());
            }
        }
        return hasDefault;
    }

    private static ObjectNode base(ObjectNode input) {
        ObjectNode out = input.deepCopy();
        out.remove(List.of("nodes", "conversation", "degradation"));
        return out;
    }

    private static Action modelValue(JsonNode node, ObjectNode input, ApiError error, JsonNode value, String mode) {
        ObjectNode out = base(input);
        out.put("text", GraphOps.asText(value));
        if ("structured".equals(node.path("config").path("format").asText())) out.set("structured", value.deepCopy());
        else out.remove("structured");
        out.set("degradation", diagnostic(node, error, mode, value));
        return action(out, "next", mode.equals("intent") ? "意图异常，使用兜底意图" : "模型异常，使用节点配置的输出", false);
    }

    private static Action reply(JsonNode node, String raw, ApiError error, String text) {
        var out = J.obj("question", raw, "text", text);
        out.set("degradation", diagnostic(node, error, "reply", J.tree(text)));
        return action(out, "next", "节点异常，以本轮结束语答复", true);
    }

    private static ObjectNode diagnostic(JsonNode node, ApiError error, String mode, JsonNode value) {
        String message = error.getMessage();
        if (message == null) message = "节点执行失败。";
        if (message.length() > 480) message = message.substring(0, 480) + "…";
        return J.obj("nodeId", node.path("id"), "code", error.code, "message", message, "mode", mode, "value", value);
    }

    private static Action action(ObjectNode out, String port, String note, boolean terminal) {
        GraphOps.outputLimit(out);
        return new Action(new GraphOps.Step(out, port, note), terminal);
    }

    /** 只有固定来源标识才启用内置契约。相同节点名称或相同输出键不足以识别。 */
    private static String builtin(JsonNode graph, JsonNode node) {
        String origin = node.path("config").path("origin").path("workflowId").asText("");
        if (GeneralWorkflows.builtIn(origin) && GraphOps.generalLane(node)) return origin;
        if (origin.isEmpty() && GeneralWorkflows.isGeneral(graph)) {
            String standalone = graph.path("_builtinWorkflowId").asText("");
            if (GeneralWorkflows.builtIn(standalone)) return standalone;
        }
        return "";
    }

    private static String mode(String builtin) {
        return GeneralWorkflows.REWRITE_ID.equals(builtin) ? "original" : "unknown";
    }

    private static JsonNode replacement(String builtin, String raw) {
        if (GeneralWorkflows.REWRITE_ID.equals(builtin)) return J.tree(raw);
        return J.obj("label", "unknown", "intensity", "unknown", "reason", "情绪识别未取得可用结果。");
    }

    private static boolean valid(String builtin, JsonNode value) {
        if (value == null) return false;
        if (GeneralWorkflows.REWRITE_ID.equals(builtin))
            return value.isTextual() && !GraphOps.trim(value.asText()).isEmpty();
        return value.isObject() && value.size() == 3 && LABELS.contains(value.path("label").asText())
                && INTENSITIES.contains(value.path("intensity").asText()) && value.path("reason").isTextual()
                && !GraphOps.trim(value.path("reason").asText()).isEmpty();
    }

    static Action carry(JsonNode graph, JsonNode node, ObjectNode input, List<JsonNode> parts, String raw, int ordinal) {
        if (!input.has(CARRY)) return null;
        JsonNode marker = input.get(CARRY);
        String builtin = builtin(graph, node);
        if (builtin.isEmpty() || !builtin.equals(marker.path("workflowId").asText())) return null;
        return general(node, input, raw, ordinal, builtin, marker.path("diagnostic"), false);
    }

    static Action check(JsonNode graph, JsonNode node, ObjectNode input, List<JsonNode> parts, String raw,
                        int ordinal, GraphOps.Step success) {
        String builtin = builtin(graph, node);
        if (builtin.isEmpty()) return null;
        String type = node.path("type").asText();
        ObjectNode out = success.output();
        JsonNode value;
        if ("flowReturn".equals(type)) {
            value = out.path("system").path(node.path("config").path("systemKey").asText());
        } else if ("end".equals(type) || "flowOutput".equals(type)) {
            value = out.has("endValue") ? out.get("endValue") : out.get("text");
        } else if ("llm".equals(type) && suppliesEnd(graph, node, builtin)) {
            value = GeneralWorkflows.REWRITE_ID.equals(builtin) ? out.path("structured").path("question") : out.path("structured");
        } else return null;
        if (valid(builtin, value)) return null;
        String message = GeneralWorkflows.REWRITE_ID.equals(builtin) ? "多轮改写未返回非空文本。" : "情绪识别返回的标签、强度或依据无效。";
        return recover(graph, node, input, parts, raw, ordinal, new ApiError(422, "GENERAL_OUTPUT_INVALID", message));
    }

    private static boolean suppliesEnd(JsonNode graph, JsonNode node, String builtin) {
        String modelId = node.path("id").asText(), target = null;
        for (var e : graph.path("edges")) {
            if (!modelId.equals(e.path("from").asText())) continue;
            if (target != null) return false;
            target = e.path("to").asText();
        }
        String path = "nodes." + modelId + ".structured" + (GeneralWorkflows.REWRITE_ID.equals(builtin) ? ".question" : "");
        for (var n : graph.path("nodes")) {
            if (!n.path("id").asText().equals(target) || !Set.of("end", "flowOutput").contains(n.path("type").asText())) continue;
            String expr = GraphOps.trim(n.path("config").path("template").asText());
            return expr.startsWith("{{") && expr.endsWith("}}") && expr.length() >= 4
                    && path.equals(GraphOps.trim(expr.substring(2, expr.length() - 2)));
        }
        return false;
    }

    private static Action general(JsonNode node, ObjectNode input, String raw, int ordinal,
                                  String builtin, JsonNode cause, boolean initial) {
        String type = node.path("type").asText();
        JsonNode value = replacement(builtin, raw);
        ObjectNode out = J.obj("question", raw, "vars", J.obj(), "text", GraphOps.asText(value));
        AgentScopes.inherit(out, input);
        if ("flowReturn".equals(type)) {
            var end = J.obj("endValue", value, "text", GraphOps.asText(value));
            if (input.has("flowTerminal")) end.set("flowTerminal", input.get("flowTerminal"));
            out = GraphOps.deterministic(node, out, List.of(end), ordinal).output();
        } else if ("end".equals(type) || "flowOutput".equals(type)) {
            out.set("endValue", value);
            if ("flowOutput".equals(type)) out.set("flowTerminal", node.path("config").path("origin").path("nodeId"));
        } else if ("llm".equals(type)) {
            JsonNode structured = GeneralWorkflows.REWRITE_ID.equals(builtin) ? J.obj("question", raw) : value;
            out.set("structured", structured);
            out.put("text", J.json(structured));
        }
        boolean returned = "flowReturn".equals(type) || "end".equals(type);
        if (!returned) {
            ObjectNode shortCause = cause.deepCopy();
            shortCause.remove("value");
            out.set(CARRY, J.obj("workflowId", builtin, "diagnostic", shortCause));
        }
        if (initial || returned) {
            ObjectNode observed = cause.deepCopy();
            observed.set("value", value);
            out.set("degradation", observed);
        }
        String note = GeneralWorkflows.REWRITE_ID.equals(builtin) ? "改写降级，采用用户原话" : "情绪降级，采用未知";
        return action(out, "branch".equals(type) ? "no" : "next", note, false);
    }

    private static Action repairBarrier(JsonNode graph, JsonNode node, ObjectNode input, String raw, int ordinal, ApiError error) {
        var out = J.obj("question", raw, "text", raw, "vars", J.obj());
        AgentScopes.inherit(out, input);
        var filled = J.obj();
        for (var key : node.path("config").path("requiredSystemKeys")) {
            String name = key.asText();
            if (out.path("system").has(name)) continue;
            String builtin = "";
            for (var n : graph.path("nodes")) {
                if (name.equals(n.path("config").path("systemKey").asText())) {
                    builtin = builtin(graph, n);
                    break;
                }
            }
            if (builtin.isEmpty()) return null;
            JsonNode value = replacement(builtin, raw);
            AgentScopes.write(out, "system", name, value, ordinal);
            filled.set(name, value);
        }
        if (filled.isEmpty()) return null;
        out.set("degradation", diagnostic(node, error, "system", filled));
        return action(out, "next", "前置缺少结果，已补齐内置系统变量", false);
    }
}

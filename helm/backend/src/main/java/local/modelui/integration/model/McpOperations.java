package local.modelui.integration.model;

import com.fasterxml.jackson.databind.JsonNode;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CancellationException;
import java.util.function.BooleanSupplier;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.integration.model.McpOperationStore.Key;
import local.modelui.workflow.GraphOps;

/** 写操作跨运行防重。模型既不能指定查证工具，也不能凭查证结果自动重发原操作。 */
final class McpOperations implements AutoCloseable {
    private static final McpOperations OFF = new McpOperations(null, Map.of());
    private final McpOperationStore store;
    private final Map<String, Key> calls;

    private McpOperations(McpOperationStore store, Map<String, Key> calls) {
        this.store = store;
        this.calls = calls;
    }

    private static ApiError invalidStatus() {
        return new ApiError(422,"MCP_OPERATION_STATUS","请绑定同服务单独的只读查证工具，并确认其接受业务键。");
    }

    // 在向模型隐藏查证工具之前，先验证它确实在本节点和冻结服务版本的授权范围内。
    static void validate(JsonNode policy, List<McpRegistry.Tool> selected) {
        if (!policy.has("operation")) return;
        var status = policy.path("operation").path("status");
        if (status.isMissingNode()) {
            if (selected.size() != 1) throw invalidStatus();
            return;
        }
        if (selected.size() != 2) throw invalidStatus();
        String name = status.path("tool").asText();
        var action = selected.stream().filter(t -> !t.ref().equals(name)).findFirst().orElseThrow(McpOperations::invalidStatus);
        if (selected.stream().noneMatch(t -> t.ref().equals(name))) throw invalidStatus();
        var schema = statusSchema(action, status);
        for (var field : schema.path("required"))
            if (!field.equals(status.path("argument"))) throw invalidStatus();
    }

    private static JsonNode statusSchema(McpRegistry.Tool action, JsonNode status) {
        String target = status.path("tool").asText();
        if (target.equals(action.ref())) throw invalidStatus();
        for (var definition : action.server().tools) {
            if (!target.equals(action.server().id + "/" + definition.path("name").asText())) continue;
            if (!definition.at("/annotations/readOnlyHint").booleanValue()) throw invalidStatus();
            return definition.path("inputSchema");
        }
        throw invalidStatus();
    }

    // 回放只验证业务键、整批唯一性、查证工具和入参。不能查写业务台账，也不能发起查证请求。
    static void checkReplay(JsonNode policy, List<McpRegistry.Call> requests) {
        if (policy.has("operation")) prepare(policy, requests);
    }

    private record Plan(Map<String, Key> calls, Map<Key, Lookup> lookups) {}

    private static Plan prepare(JsonNode policy, List<McpRegistry.Call> requests) {
        var operation = policy.path("operation");
        var status = operation.path("status");
        var calls = new LinkedHashMap<String, Key>();
        var distinct = new HashSet<String>();
        var lookups = new HashMap<Key, Lookup>();
        if (requests.isEmpty()) throw new ApiError(422,"MCP_CALL_REQUIRED","业务操作缺少实际调用。");
        var action = requests.getFirst().tool();
        var schema = status.isMissingNode() ? null : statusSchema(action, status);
        String lookup = schema == null ? null : McpOperationStore.lookup(action, operation, schema);
        for (var request : requests) {
            if (action != request.tool()) throw invalidStatus();
            var value = request.args().at(operation.path("keyPath").asText());
            String text = value.asText("");
            if ((!value.isTextual() && !value.isIntegralNumber()) || text.isEmpty()
                    || !GraphOps.trim(text).equals(text) || text.codePointCount(0, text.length()) > 256
                    || text.codePoints().anyMatch(Character::isISOControl))
                throw new ApiError(422,"MCP_OPERATION_KEY","业务键须为 1 至 256 字的无首尾空白、无控制字符的字符串或整数。");
            var key = McpOperationStore.key(action, value, request.args(), lookup);
            if (!distinct.add(key.id()) || calls.put(request.id(), key) != null)
                throw new ApiError(422,"MCP_OPERATION_DUPLICATE","同一批中出现重复业务键或调用编号，本批未派发。");
            if (schema != null) {
                JsonNode query = J.obj(status.path("argument").asText(), value);
                try {
                    new McpToolPolicy(policy).callArguments(J.json(query), schema);
                } catch (ApiError invalid) {
                    throw invalidStatus();
                }
                lookups.put(key, new Lookup(action.server(), status, value, query));
            }
        }

        return new Plan(calls, lookups);
    }

    static McpOperations reserve(McpRegistry registry, ProvidersHttp http, String run, String node, JsonNode policy,
                                 List<McpRegistry.Call> requests, BooleanSupplier cancelled) {
        if (!policy.has("operation")) return OFF;
        var plan = prepare(policy, requests);
        if (cancelled.getAsBoolean()) throw new CancellationException();
        var store = new McpOperationStore(registry.db, run);
        try {
            var block = store.reserve(plan.calls().values());
            if (block == null) return new McpOperations(store, plan.calls());
            String state = block.state();
            boolean check = "checking".equals(state);
            var event = J.obj("state", state, "checked", false);
            String prefix = "";
            if (plan.calls().size() > 1) {
                int position = new ArrayList<>(plan.calls().values()).indexOf(block.key()) + 1;
                event.put("position", position).put("batchSize", plan.calls().size());
                prefix = "本批未派发。第 " + position + " 笔";
            }
            if (check) {
                registry.log(run, node, "mcp.operation", event);
                state = plan.lookups().get(block.key()).verify(http, cancelled) ? "verified" : "unknown";
                store.change(block.key(), "checking", state);
                event.put("state", state).put("checked", true);
            }
            registry.log(run, node, "mcp.operation", event);
            throw blocked(state, prefix);
        } catch (RuntimeException | Error error) {
            store.close();
            throw error;
        }
    }

    private static ApiError blocked(String state, String prefix) {
        return switch (state) {
            case "pending" -> new ApiError(409,"MCP_OPERATION_PENDING",prefix+"业务操作正在执行或查证，未重复派发。");
            case "conflict" -> new ApiError(409,"MCP_OPERATION_CONFLICT",prefix+"业务键对应的参数不同，未重复派发。");
            case "verified" -> new ApiError(409,"MCP_OPERATION_CONFIRMED",prefix+"原业务已由只读查证确认达到指定状态，未重复派发。");
            case "confirmed" -> new ApiError(409,"MCP_OPERATION_CONFIRMED",prefix+"原操作已有工具回执，未重复派发。请按原回执核对业务结果。");
            default -> new ApiError(409,"MCP_OPERATION_UNKNOWN",prefix+"原操作结果尚未确认，未重复派发。请核对业务记录。");
        };
    }

    private record Lookup(McpRegistry.Server server, JsonNode status, JsonNode value, JsonNode query) {
        boolean verify(ProvidersHttp http, BooleanSupplier cancelled) {
            if (cancelled.getAsBoolean()) throw new CancellationException();
            String name = status.path("tool").asText().substring(server.id.length() + 1);
            try (var session = McpSession.open(server, http, cancelled)) {
                if (cancelled.getAsBoolean()) throw new CancellationException();
                var result = session.send("tools/call", J.obj("name", name, "arguments", query), true, true);
                if (!result.path("content").isArray() || !result.path("structuredContent").isObject()
                        || result.has("isError") && (!result.path("isError").isBoolean() || result.path("isError").booleanValue()))
                    return false;
                var echoed = result.at(status.path("keyPath").asText());
                var state = result.at(status.path("statePath").asText());
                return value.equals(echoed) && (state.isTextual() || state.isIntegralNumber() || state.isBoolean())
                        && state.asText().equals(status.path("success").textValue());
            } catch (ApiError invalid) {
                // 如查证也超时、拒绝或回执不完整，不向新运行泄露业务内容，继续阻止原操作。
                return false;
            }
        }
    }

    boolean enabled() { return store != null; }
    void dispatch(McpRegistry.Call call) {
        if (enabled()) store.change(calls.get(call.id()), "reserved", "dispatching");
    }
    void confirm(McpRegistry.Call call) {
        if (enabled()) store.change(calls.get(call.id()), "dispatching", "confirmed");
    }
    @Override public void close() {
        if (enabled()) store.close();
    }
}

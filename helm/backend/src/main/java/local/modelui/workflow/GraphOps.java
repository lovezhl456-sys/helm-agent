package local.modelui.workflow;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.core.WorkflowDefaults;
import local.modelui.knowledge.definition.RecallOptions;

/** 版本 1 画布协议。执行快照和可编辑草稿共用同一套默认值、端口和顺序。 */
public final class GraphOps {
    public static final int TEXT_MAX = 64 * 1024;
    public static final int RECORD_MAX = 256 * 1024;
    public static final int OUTPUTS_MAX = 512 * 1024;

    static final JsonNodeFactory F = JsonNodeFactory.instance;
    static final JsonNode FIXTURES = loadFixtures();
    private static final Pattern ID = Pattern.compile("[A-Za-z0-9_-]+");
    private static final Pattern SYSTEM_KEY = Pattern.compile("[A-Za-z][A-Za-z0-9_]{0,63}");
    private static final Pattern GENERAL_PARALLEL_GROUP = Pattern.compile("(?:w[0-9a-f]{16}_)*agent_general");
    private static final Set<String> PROTOTYPE_KEYS = Set.of("constructor", "prototype");
    private static final Set<String> GENERAL_PARALLEL_TYPES = Set.of("flowInput", "flowOutput", "flowReturn",
            "llm", "text", "prompt", "branch", "classify", "merge", "variable");
    private static final Pattern MODEL_ID = Pattern.compile("(?:openai|deepseek|qwen|legacy)/[A-Za-z0-9._:-]{1,128}");
    private static final Pattern TOOL_NAME = Pattern.compile("[A-Za-z0-9_.-]{1,128}");
    private static final String UUID_HYPHEN = "[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}";
    private static final Pattern UUID_REF = Pattern.compile("(?:[0-9a-fA-F]{32}|" + UUID_HYPHEN
            + "|urn:uuid:" + UUID_HYPHEN + "|\\{" + UUID_HYPHEN + "\\})");
    private static final Set<String> EFFORTS = Set.of("none", "low", "medium", "high", "xhigh", "max");
    // Rust 模板 regex 使用 Unicode White_Space 并额外包含 BOM。
    private static final Pattern TOKEN = Pattern.compile("\\{\\{[\\p{IsWhite_Space}\\uFEFF]*([\\p{L}\\p{N}_.-]+)[\\p{IsWhite_Space}\\uFEFF]*}}");

    public record Inputs(ObjectNode context, JsonNode recorded) {}
    public record Step(ObjectNode output, String port, String note) {}
    private record EdgeKey(String from, String port, String to) {}

    private GraphOps() {}

    private static JsonNode loadFixtures() {
        try (InputStream in = GraphOps.class.getResourceAsStream("/nodes/fixtures.json")) {
            if (in == null) throw new IllegalStateException("缺少内置节点资源 /nodes/fixtures.json");
            return J.readTree(in);
        } catch (IOException error) {
            throw new ExceptionInInitializerError(error);
        }
    }

    public static JsonNode catalog() {
        return FIXTURES.deepCopy();
    }

    public static ObjectNode parse(JsonNode raw) {
        return normalize(raw, true);
    }

    public static ObjectNode draft(JsonNode raw) {
        return normalize(raw, false);
    }

    static boolean white(int c) {
        return (c >= 9 && c <= 13) || c == 32 || c == 0xa0 || c == 0x1680
                || (c >= 0x2000 && c <= 0x200a) || c == 0x2028 || c == 0x2029
                || c == 0x202f || c == 0x205f || c == 0x3000 || c == 0xfeff;
    }

    public static String trim(String value) {
        int start = 0, end = value.length();
        while (start < end && white(value.charAt(start))) start++;
        while (end > start && white(value.charAt(end - 1))) end--;
        return value.substring(start, end);
    }

    private static String name(JsonNode raw, String fallback) {
        String normalized = raw.isTextual() ? trim(raw.textValue()) : "";
        return normalized.isEmpty() ? fallback : normalized;
    }

    private static ApiError invalid(String message, String path) {
        return new ApiError(422, "GRAPH_INVALID", message).at(path);
    }

    private static String identifier(JsonNode raw, String path) {
        if (!raw.isTextual() || !ID.matcher(raw.textValue()).matches()) throw invalid("编号格式无效。", path);
        return raw.textValue();
    }

    private static boolean numeric(JsonNode value) {
        return value.isNumber() && Double.isFinite(value.doubleValue());
    }

    private static ObjectNode normalize(JsonNode raw, boolean requireEnd) {
        if (raw == null || !raw.path("version").isNumber() || raw.path("version").doubleValue() != 1.0) {
            throw invalid("需要版本 1 的工作流。", "graph.version");
        }
        JsonNode nodes = raw.path("nodes"), edges = raw.path("edges");
        if (!nodes.isArray()) throw invalid("nodes 应是数组。", "graph.nodes");
        if (!edges.isArray()) throw invalid("edges 应是数组。", "graph.edges");
        if (nodes.size() > 128) throw new ApiError(422, "LIMIT_EXCEEDED", "展开后共 "+nodes.size()+" 个节点，最多 128 个，请减少子流程或节点。").at("graph.nodes");
        if (edges.size() > 512) throw new ApiError(422, "LIMIT_EXCEEDED", "展开后共 "+edges.size()+" 条连线，最多 512 条，请减少子流程或连线。").at("graph.edges");

        ObjectNode graph = F.objectNode();
        graph.put("version", 1);
        graph.put("name", name(raw.path("name"), "未命名工作流"));
        // 仅记录主动选择的场景来源，不用图形相似度推测历史画布的身份。
        if(raw.has("sourceScene")){
            if(!raw.path("sourceScene").isTextual()||!raw.path("sourceScene").asText().matches("[a-zA-Z0-9_-]{1,64}"))
                throw invalid("场景来源标识无效。","graph.sourceScene");
            graph.set("sourceScene",raw.get("sourceScene"));
        }
        if (raw.has("workflowType") && !"scenario".equals(raw.path("workflowType").textValue())) {
            if (!"general".equals(raw.path("workflowType").textValue()))
                throw invalid("工作流类型无效。", "graph.workflowType");
            if (!validSystemKey(raw.path("outputKey")))
                throw invalid("通用工作流需要有效的系统变量名。", "graph.outputKey");
            graph.put("workflowType", "general").set("outputKey", raw.get("outputKey"));
        } else if (raw.has("outputKey")) {
            throw invalid("仅通用工作流可以配置系统变量名。", "graph.outputKey");
        }
        ArrayNode cleanNodes = graph.putArray("nodes");
        Map<String, String> types = new HashMap<>();
        int starts = 0, ends = 0;
        for (int i = 0; i < nodes.size(); i++) {
            JsonNode node = nodes.get(i);
            String path = "graph.nodes[" + i + "]";
            String id = identifier(node.path("id"), path + ".id");
            String type = node.path("type").asText("");
            JsonNode spec = FIXTURES.path("types").get(type);
            if (spec == null) throw invalid("未知节点类型。", path + ".type").node(id);
            if (types.putIfAbsent(id, type) != null) throw invalid("节点编号重复。", path + ".id").node(id);
            ObjectNode config = normalizeConfig(node.get("config"), type, spec, path + ".config", id);
            if (node.path("config").has("toolPolicy")) {
                String field = path + ".config.toolPolicy";
                if (!"llm".equals(type)) throw invalid("只有模型节点可设置工具执行要求。", field).node(id);
                normalizeToolPolicy(node.path("config").path("toolPolicy"), config, field, id);
                if (config.has("toolPolicy") && GeneralWorkflows.isGeneral(graph))
                    throw invalid("通用前置工作流不能执行 MCP 工具。", field).node(id);
            }
            ToolPolicyConfig.modelOptions(node.path("config"),config,type,path+".config",id);
            ObjectNode item = cleanNodes.addObject();
            item.put("id", id);
            item.put("type", type);
            item.put("name", name(node.path("name"), spec.path("title").textValue()));
            for (String axis : List.of("x", "y")) {
                if (!numeric(node.path(axis))) throw invalid("坐标应为有限数。", path + "." + axis).node(id);
                item.set(axis, node.get(axis));
            }
            item.set("config", config);
            if (type.equals("start")) starts++;
            if (type.equals("end")) ends++;
        }
        if (starts != 1) throw invalid("每个工作流需要一个开始节点。", "graph.nodes");
        if (requireEnd && ends == 0) throw invalid("请先添加并连接一个结束节点。", "graph.nodes");

        ArrayNode cleanEdges = graph.putArray("edges");
        Set<String> edgeIds = new HashSet<>();
        Set<EdgeKey> routes = new HashSet<>();
        for (int i = 0; i < edges.size(); i++) {
            JsonNode edge = edges.get(i);
            String path = "graph.edges[" + i + "]";
            String id = identifier(edge.path("id"), path + ".id");
            String from = edge.path("from").asText(""), port = edge.path("port").asText(""), to = edge.path("to").asText("");
            if (!edgeIds.add(id)) throw invalid("连线编号重复。", path + ".id").edge(id);
            if (!edge.path("from").isTextual() || !types.containsKey(from)) throw invalid("找不到来源节点。", path + ".from").edge(id);
            if (!edge.path("to").isTextual() || !types.containsKey(to)) throw invalid("找不到目标节点。", path + ".to").edge(id);
            String source = types.get(from), target = types.get(to);
            boolean validPort = source.equals("branch") ? port.equals("yes") || port.equals("no") : port.equals("next");
            if (from.equals(to) || target.equals("start") || source.equals("end") || !validPort) {
                throw invalid("两个端口无法连接。", path + ".port").edge(id);
            }
            if (!edge.has("route") && !routes.add(new EdgeKey(from, port, to))) throw invalid("这两个端口已经连接。", path + ".to").edge(id);
            ObjectNode item = cleanEdges.addObject();
            item.put("id", id).put("from", from).put("port", port).put("to", to);
            if(edge.has("route")) item.set("route",GraphRoutes.normalize(edge.get("route"),id));
            if (edge.has("points")) {
                JsonNode points = edge.get("points");
                if (!points.isArray()) throw invalid("转向点坐标应为有限数。", path + ".points").edge(id);
                ArrayNode clean = F.arrayNode();
                for (JsonNode point : points) {
                    if (!numeric(point.path("x")) || !numeric(point.path("y"))) {
                        throw invalid("转向点坐标应为有限数。", path + ".points").edge(id);
                    }
                    ObjectNode p = clean.addObject();
                    p.set("x", point.get("x"));
                    p.set("y", point.get("y"));
                }
                if (clean.size() > 64) throw invalid("每条连线最多 64 个转向点。", path + ".points").edge(id);
                if (!clean.isEmpty()) item.set("points", clean);
            }
            if (edge.has("breakpoint")) {
                item.set("breakpoint", GraphBreakpoints.normalize(edge.get("breakpoint"), path + ".breakpoint", id));
            }
        }
        var ordered = order(graph);
        if (requireEnd) {
            SourceValidation.check(graph);
            GraphRoutes.check(graph);
            checkExternalPaths(graph, ordered);
        }
        return graph;
    }

    /** 在任一可能写入的接口或工具派发前，核实从开始节点可达的全部出口。草稿仍可断线保存。 */
    public static void checkExternalPaths(JsonNode graph, List<JsonNode> ordered) {
        Map<String,List<JsonNode>> outgoing = new HashMap<>();
        for (JsonNode edge : graph.path("edges"))
            outgoing.computeIfAbsent(edge.path("from").asText(), k -> new ArrayList<>()).add(edge);
        Set<String> reachable = new HashSet<>();
        boolean external = false;
        ApiError missing = null;
        for (JsonNode node : ordered) {
            String id = node.path("id").asText(), type = node.path("type").asText();
            if (!type.equals("start") && !reachable.contains(id)) continue;
            if (type.equals("api") || type.equals("llm") && !node.path("config").path("mcpTools").isEmpty())
                external = true;
            var ports = new HashSet<String>();
            for (JsonNode edge : outgoing.getOrDefault(id,List.of())) {
                reachable.add(edge.path("to").asText());
                ports.add(edge.path("port").asText());
            }
            if (type.equals("end") || missing != null) continue;
            for (String port : type.equals("branch") ? List.of("yes","no") : List.of("next")) {
                if (!ports.contains(port)) {
                    missing = GraphRoutes.deadEnd(id,port);
                    break;
                }
            }
        }
        if (external && missing != null) throw missing;
    }

    private static ObjectNode normalizeConfig(JsonNode config, String type, JsonNode spec, String path, String id) {
        if (config == null || config.isNull()) config = F.objectNode();
        if (!config.isObject()) throw invalid("节点配置应为对象。", path).node(id);
        ObjectNode normalized = F.objectNode();
        for (JsonNode field : spec.path("fields")) {
            String key = field.path("key").textValue();
            if ("variable".equals(type) && "scope".equals(key) && !config.has(key)) continue;
            JsonNode value = config.has(key) ? config.get(key) : field.get("default");
            if (!value.isTextual() || (field.has("choices") && !contains(field.get("choices"), value))) {
                throw invalid("节点配置值无效。", path + "." + key).node(id);
            }
            normalized.set(key, value);
        }
        if (config.has("parallelGroup")) {
            String group=config.path("parallelGroup").asText("");
            boolean allowed = GENERAL_PARALLEL_GROUP.matcher(group).matches()
                    ? config.path("origin").isObject() && GENERAL_PARALLEL_TYPES.contains(type)
                    : Set.of("llm","knowledge","recall").contains(type);
            if(!allowed||!group.matches("[a-zA-Z0-9_-]{1,64}"))throw invalid("并行组无效。",path+".parallelGroup").node(id);
            normalized.put("parallelGroup",group);
        }
        if(config.has("agentRole")){
            String role=config.path("agentRole").asText("");
            if(!Set.of("intent","answer","resources","flow").contains(role))throw invalid("模板绑定位置无效。",path).node(id);
            normalized.put("agentRole",role);
        }
        if(config.has("origin") && config.path("origin").isObject()){
            var origin=config.get("origin");
            normalized.set("origin",J.obj("workflowId",Checks.uuid(origin.path("workflowId").asText()),"revision",Checks.positive(origin.path("revision")),"nodeId",origin.path("nodeId").asText()));
        }
        if (config.has("systemKey")) {
            if (!"flowReturn".equals(type) || !normalized.has("origin") || !validSystemKey(config.path("systemKey")))
                throw invalid("通用流程返回的系统变量名无效。", path + ".systemKey").node(id);
            normalized.set("systemKey", config.get("systemKey"));
        }
        if (config.has("requiredSystemKeys")) {
            JsonNode keys = config.get("requiredSystemKeys");
            if (!"prompt".equals(type) || !keys.isArray() || keys.isEmpty() || keys.size() > 16)
                throw invalid("前置流程汇合配置无效。", path + ".requiredSystemKeys").node(id);
            var seen = new HashSet<String>();
            for (JsonNode key : keys) {
                if (!validSystemKey(key) || !seen.add(key.textValue()))
                    throw invalid("前置流程系统变量名无效或重复。", path + ".requiredSystemKeys").node(id);
            }
            normalized.set("requiredSystemKeys", keys.deepCopy());
        }
        if(type.equals("recall")){
            if(config.has("libraries") && (!config.path("libraries").isArray()||config.path("libraries").size()>16))throw invalid("知识库列表无效。",path).node(id);
            var libs=J.arr();var known=new HashSet<String>();
            for(var entry:config.path("libraries")){String lib=Checks.uuid(entry.asText());if(known.add(lib))libs.add(lib);}
            normalized.set("libraries",libs);
            RecallOptions.top(normalized.path("topK"));
        }
        if((type.equals("recall")||type.equals("knowledge"))&&config.has("contentTags"))
            normalized.set("contentTags",RecallOptions.tags(config.path("contentTags")));
        if ((type.equals("api") || type.equals("function")) && config.has("bindings")) {
            if (!config.path("bindings").isObject()) throw invalid("输入映射需要是对象。",path+".bindings").node(id);
            normalized.set("bindings", config.path("bindings").deepCopy());
        }
        if (type.equals("knowledge") && config.has("libraryId")) {
            if (!config.path("libraryId").isTextual() || !config.path("topK").asText("5").matches("(?:[1-9]|10)")) throw invalid("知识库或返回条数无效。",path).node(id);
            normalized.set("libraryId",config.get("libraryId"));
            normalized.put("topK",config.path("topK").asText("5"));
        }
        if (type.equals("llm")) {
            if (config.has("outputSchema") || normalized.path("format").asText().equals("structured")) {
                JsonNode schema=config.path("outputSchema");
                try { NodeFields.checkSchema(schema); } catch(ApiError error) { throw error.node(id); }
                if (!schema.path("type").asText().equals("object")) throw invalid("输出根类型应为对象。",path+".outputSchema").node(id);
                normalized.set("outputSchema",schema.deepCopy());
            }
            if (config.has("requiredTool")) {
                if (!config.path("requiredTool").isTextual()||!TOOL_NAME.matcher(config.path("requiredTool").asText()).matches())
                    throw invalid("所需 MCP 工具名称无效。", path + ".requiredTool").node(id);
                normalized.set("requiredTool",config.get("requiredTool"));
            }
            if (config.has("mcpTools")) {
                JsonNode refs = config.get("mcpTools");
                if (!validRefs(refs)) throw invalid("MCP 工具引用无效或超过 16 个。", path + ".mcpTools").node(id);
                normalized.set("mcpTools", refs.deepCopy());
            }
            for (String key : List.of("modelId", "reasoningEffort", "fastMode")) {
                if (!config.has(key)) continue;
                JsonNode value = config.get(key);
                boolean valid = switch (key) {
                    case "modelId" -> value.isTextual() && MODEL_ID.matcher(value.textValue()).matches();
                    case "reasoningEffort" -> value.isTextual() && EFFORTS.contains(value.textValue());
                    default -> value.isBoolean();
                };
                if (!valid) throw invalid("模型选项无效。", path + "." + key).node(id);
                normalized.set(key, value);
            }
            // 不为历史画布补写默认字段，避免旧工作流编辑和执行时的摘要发生变化。
            if (config.has("toolCallMode")) {
                String mode = config.path("toolCallMode").asText("");
                if (!mode.equals("compat") && !mode.equals("strict"))
                    throw invalid("工具调用模式须为兼容或严格。", path + ".toolCallMode").node(id);
                normalized.put("toolCallMode", mode);
            }
            if (config.has("backupModelId")) {
                String backup = config.path("backupModelId").asText("");
                String field = path + ".backupModelId";
                if (!"strict".equals(normalized.path("toolCallMode").textValue()))
                    throw invalid("只有严格模式可配置备用模型。", field).node(id);
                if (!MODEL_ID.matcher(backup).matches())
                    throw invalid("备用模型编号无效。", field).node(id);
                if (backup.equals(normalized.path("modelId").textValue()))
                    throw invalid("备用模型必须与主模型不同。", field).node(id);
                normalized.put("backupModelId", backup);
            }
        }
        if (config.has("onError")) {
            normalized.set("onError", FallbackPolicy.validate(type, normalized, config.get("onError"), path + ".onError", id));
        }
        return normalized;
    }

    static boolean validSystemKey(JsonNode key) {
        return key.isTextual() && SYSTEM_KEY.matcher(key.textValue()).matches()
                && !PROTOTYPE_KEYS.contains(key.textValue());
    }

    public static boolean generalLane(JsonNode node) {
        return GENERAL_PARALLEL_TYPES.contains(node.path("type").asText())
                && GENERAL_PARALLEL_GROUP.matcher(node.path("config").path("parallelGroup").asText()).matches();
    }

    private static boolean contains(JsonNode array, JsonNode value) {
        for (JsonNode item : array) if (item.equals(value)) return true;
        return false;
    }

    private static void normalizeToolPolicy(JsonNode policy, ObjectNode config, String path, String id) {
        String mode = policy.path("mode").asText("");
        if (!policy.isObject() || !Set.of("auto", "required", "receipt").contains(mode))
            throw invalid("工具执行要求无效。", path + ".mode").node(id);
        boolean receipt = "receipt".equals(mode);
        boolean status = policy.has("statusPath") || policy.has("expectedStatus");
        int fields = 1;
        if (policy.has("batchSize")) {
            JsonNode batch = policy.get("batchSize");
            if (!"required".equals(mode) || !batch.isIntegralNumber() || !batch.canConvertToInt()
                    || batch.intValue() < 1 || batch.intValue() > 8)
                throw invalid("仅必须调用模式可指定单批调用次数，请填写 1 到 8 的整数。", path + ".batchSize").node(id);
            fields++;
        }
        if (receipt) {
            fields += status ? 3 : 1;
            String value = policy.path("valuePath").asText("");
            if (!structuredPointer(value) && !(value.length() <= 256 && value.matches("/content/(?:0|[1-9][0-9]*)/text")))
                throw invalid("请填写工具文本或结构化回执字段的有效路径。", path + ".valuePath").node(id);
            if (status) {
                if (!structuredPointer(policy.path("statusPath").asText("")))
                    throw invalid("状态路径须指向结构化回执字段。", path + ".statusPath").node(id);
                String expected = policy.path("expectedStatus").textValue();
                if (expected == null || expected.isEmpty() || expected.length() > 128 || !expected.equals(trim(expected)))
                    throw invalid("期望状态须为 1 至 128 字的文本，首尾不得有空白。", path + ".expectedStatus").node(id);
            }
        }
        // 自动模式不改变历史图、运行快照及预检令牌。
        if ("auto".equals(mode)) {
            if (policy.size()!=1) throw invalid("自动模式不能附加执行要求。",path).node(id);
            return;
        }
        int tools = config.path("mcpTools").size();
        if (tools == 0) throw invalid("请先绑定至少一个 MCP 工具。", path).node(id);
        int extra = ToolPolicyConfig.validate(policy,config.path("mcpTools"),path,id);
        if (policy.size() != fields+extra)
            throw invalid("工具执行要求包含多余字段。", path).node(id);
        int actions = tools - (policy.path("operation").has("status") ? 1 : 0);
        if (receipt && (actions != 1 || !"plain".equals(config.path("format").textValue())))
            throw invalid("核对回执要求仅绑定一个 MCP 工具，并使用纯文本答复。", path).node(id);
        config.set("toolPolicy", policy.deepCopy());
    }

    private static boolean structuredPointer(String path) {
        if (path.length() > 256 || !path.startsWith("/structuredContent/") || path.endsWith("/") || path.contains("//"))
            return false;
        // JsonNode.at 对错误的 ~ 转义较宽松，保存时先按 JSON Pointer 约束拒绝。
        for (int i = path.indexOf('~'); i >= 0; i = path.indexOf('~', i + 2)) {
            if (!path.startsWith("~0", i) && !path.startsWith("~1", i)) return false;
        }
        return true;
    }

    public static boolean validRefs(JsonNode refs) {
        if (!refs.isArray() || refs.size() > 16) return false;
        Set<String> seen = new HashSet<>();
        for (JsonNode ref : refs) {
            if (!ref.isTextual()) return false;
            String s = ref.textValue();
            int slash = s.indexOf('/');
            if (slash < 0 || !seen.add(s) || !UUID_REF.matcher(s.substring(0, slash)).matches()
                    || !TOOL_NAME.matcher(s.substring(slash + 1)).matches()) return false;
        }
        return true;
    }

    /** 用原始节点顺序初始化 FIFO，同批被释放的节点依原始边顺序入队。 */
    public static List<JsonNode> order(JsonNode graph) {
        Map<String, Integer> degrees = new LinkedHashMap<>();
        Map<String, List<String>> outgoing = new HashMap<>();
        Map<String, JsonNode> nodes = new HashMap<>();
        for (JsonNode node : graph.path("nodes")) {
            String id = node.path("id").textValue();
            degrees.put(id, 0);
            outgoing.put(id, new ArrayList<>());
            nodes.put(id, node);
        }
        for (JsonNode edge : graph.path("edges")) {
            String from = edge.path("from").textValue(), to = edge.path("to").textValue();
            outgoing.get(from).add(to);
            degrees.put(to, degrees.get(to) + 1);
        }
        ArrayDeque<String> ready = new ArrayDeque<>();
        degrees.forEach((id, degree) -> { if (degree == 0) ready.addLast(id); });
        List<JsonNode> result = new ArrayList<>(nodes.size());
        while (!ready.isEmpty()) {
            String id = ready.removeFirst();
            result.add(nodes.get(id));
            for (String target : outgoing.get(id)) {
                int left = degrees.get(target) - 1;
                degrees.put(target, left);
                if (left == 0) ready.addLast(target);
            }
        }
        if (result.size() != nodes.size()) throw invalid("连线形成循环。", "graph.edges");
        return result;
    }

    public static String field(JsonNode node, String key) {
        return node.path("config").path(key).textValue();
    }

    public static JsonNode read(JsonNode context, String path) {
        // 直接调试画布时没有持久会话，整域绑定仍应取得一个空对象。
        if (AgentScopes.root(path) && !context.has(path)) return J.obj();
        JsonNode value = context;
        for (String part : trim(path).split("\\.", -1)) {
            if (value == null) return null;
            if (value.isArray()) {
                if (part.isEmpty() || !part.matches("\\+?[0-9]+")) return null;
                try { value = value.get(Integer.parseInt(part)); }
                catch (NumberFormatException ignored) { return null; }
            } else {
                value = value.get(part);
            }
        }
        return value;
    }

    public static String asText(JsonNode value) {
        return value.isTextual() ? value.textValue() : J.json(value);
    }

    public static ApiError dataLimit() {
        return new ApiError(422, "DATA_LIMIT", "节点输入或输出超过设计上限。");
    }

    public static int bytes(String value) {
        return value.getBytes(StandardCharsets.UTF_8).length;
    }

    public static void recordLimit(JsonNode value) {
        if (bytes(J.json(value)) > RECORD_MAX) throw dataLimit();
    }

    public static void outputLimit(JsonNode value) {
        JsonNode text = value.get("text");
        if (text != null && text.isTextual() && bytes(text.textValue()) > TEXT_MAX) throw dataLimit();
        recordLimit(value);
    }

    public static String expand(String template, JsonNode context) {
        Matcher matcher = TOKEN.matcher(template);
        StringBuilder out = new StringBuilder();
        int offset = 0, byteCount = 0;
        while (matcher.find()) {
            String part = template.substring(offset, matcher.start()), key = matcher.group(1);
            JsonNode value = read(context, key);
            if (value == null && !AgentScopes.scopedReference(key))
                throw new ApiError(422, "TEMPLATE_FIELD_MISSING", "找不到上游字段「" + key + "」。请检查模板或连线。");
            String replacement = value == null ? "" : asText(value);
            byteCount += bytes(part) + bytes(replacement);
            if (byteCount > RECORD_MAX) throw dataLimit();
            out.append(part).append(replacement);
            offset = matcher.end();
        }
        String rest = template.substring(offset);
        if (byteCount + bytes(rest) > RECORD_MAX) throw dataLimit();
        return out.append(rest).toString();
    }

    static JsonNode scopeValue(String template, JsonNode context) {
        var reference = TOKEN.matcher(trim(template));
        if (reference.matches()) {
            JsonNode value = read(context, reference.group(1));
            if (value != null) return value.deepCopy();
        }
        return F.textNode(expand(template, context));
    }

    public static Inputs inputs(List<JsonNode> parts, String question) {
        return inputs(parts, question, J.obj());
    }

    public static Inputs inputs(List<JsonNode> parts, String question, JsonNode profile) {
        if (parts.isEmpty()) {
            ObjectNode ctx = F.objectNode().put("question", question).put("text", question);
            ctx.set("vars", F.objectNode());
            AgentScopes.initialize(ctx, profile);
            return new Inputs(ctx, ctx.deepCopy());
        }
        if (parts.size() == 1) {
            ObjectNode context = parts.get(0).deepCopy();
            // 诊断属于实际发生降级的节点。需要引用时仍可通过 nodes.<id>.degradation 读取。
            context.remove("degradation");
            context.remove(WorkflowDefaults.APPROVED_ACTIONS);
            return new Inputs(context, parts.get(0).deepCopy());
        }
        ArrayNode recorded = F.arrayNode();
        parts.forEach(recorded::add);
        recordLimit(recorded);
        ObjectNode ctx = F.objectNode();
        List<String> texts = new ArrayList<>();
        for (JsonNode part : parts) {
            ctx.setAll((ObjectNode) part);
            texts.add(part.path("text").asText());
        }
        ctx.remove("degradation");
        ctx.remove(WorkflowDefaults.APPROVED_ACTIONS);
        AgentScopes.merge(ctx, parts);
        ctx.put("text", String.join("\n", texts));
        return new Inputs(ctx, recorded);
    }

    public static Step deterministic(JsonNode node, JsonNode context, List<JsonNode> parts) {
        return deterministic(node, context, parts, 0);
    }

    public static Step deterministic(JsonNode node, JsonNode context, List<JsonNode> parts, int ordinal) {
        return GraphNodes.execute(node, context, parts, ordinal);
    }

    public static boolean breakpointMatches(JsonNode breakpoint, JsonNode data) {
        return GraphBreakpoints.matches(breakpoint, data);
    }
}

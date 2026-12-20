package local.modelui.workflow;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import local.modelui.core.ApiError;
import local.modelui.core.J;

/** 执行无外部副作用的节点；模型请求和人工审批由运行引擎处理。 */
final class GraphNodes {
    private static final Pattern ORDER = Pattern.compile("(?<![A-Za-z0-9_\\p{Pd}])[A-Za-z][0-9]{4,}(?![A-Za-z0-9_\\p{Pd}])");
    private static final Pattern SPACES = Pattern.compile("[ \\t]+");
    private static final Pattern VARIABLE = Pattern.compile("[A-Za-z_][A-Za-z0-9_]*");
    private static final Pattern RULE_EQUALS = Pattern.compile("[=＝]");
    private static final Pattern KEYWORDS = Pattern.compile("[,，、|]");
    private static final Set<String> RESERVED = Set.of("__proto__", "constructor", "prototype");

    private GraphNodes() {}

    static GraphOps.Step execute(JsonNode node, JsonNode context, List<JsonNode> parts, int ordinal) {
        ObjectNode output = context.deepCopy();
        String port = "next", note = "";
        switch (node.path("type").asText()) {
            case "start" -> { }
            case "flowSlot" -> throw new ApiError(422,"WORKFLOW_BINDING_REQUIRED","请先为流程绑定选择业务工作流并生成主图。");
            case "converge" -> {
                String intent=context.path("structured").path("intent").asText(context.path("intent").asText("other"));
                output.put("intent",intent);
                if(context.has("knowledgeText"))output.set("text",context.get("knowledgeText"));
                note="已汇合 "+parts.size()+" 路";
            }
            case "flowInput" -> {
                String input=expandField(node,"inputTemplate",context);
                output=J.obj("question",input,"text",input,"vars",J.obj());
                AgentScopes.inherit(output, context);
                note="进入业务工作流";
            }
            case "flowReturn" -> {
                var results=J.arr();var texts=new java.util.ArrayList<String>();
                var terminals=J.arr();
                for(var part:parts){
                    results.add(part.has("endValue")?part.get("endValue"):part.path("text"));
                    texts.add(part.path("text").asText());
                    if(part.hasNonNull("flowTerminal"))terminals.add(part.get("flowTerminal"));
                }
                output.put("text",String.join("\n",texts));
                output.set("workflowResult",J.obj("origin",node.path("config").path("origin"),"outputs",results,"terminals",terminals));
                output.remove("flowTerminal");
                note="业务流程已返回";
                var systemKey = node.path("config").get("systemKey");
                if (systemKey != null) {
                    if (results.size() != 1)
                        throw new ApiError(422, "GENERAL_OUTPUT_INVALID", "通用工作流应返回一个结果。");
                    AgentScopes.write(output, "system", systemKey.asText(), results.get(0), ordinal);
                    note = "写入 system." + systemKey.asText();
                }
            }
            case "end", "prompt","flowOutput" -> {
                if("flowOutput".equals(node.path("type").asText()) && node.path("config").path("origin").has("nodeId"))
                    output.set("flowTerminal",node.path("config").path("origin").get("nodeId"));
                JsonNode required = node.path("config").path("requiredSystemKeys");
                String text = expandField(node, "template", context);
                if (required.isArray()) {
                    for (JsonNode key : required)
                        if (!context.path("system").has(key.asText()))
                            throw new ApiError(422, "GENERAL_OUTPUT_MISSING", "前置工作流未返回 system." + key.asText() + "。");
                    // 场景读取的是前置流程的系统变量，不继承它们的临时节点字段。
                    output = J.obj("question", context.get("question"), "text", text, "vars", J.obj());
                    AgentScopes.inherit(output, context);
                    note = "已汇合 " + required.size() + " 个通用流程";
                } else {
                    output.put("text", text);
                }
                String template=GraphOps.trim(GraphOps.field(node,"template"));
                if (!"prompt".equals(node.path("type").asText()) && template.matches("\\{\\{\\s*nodes\\.[\\p{L}\\p{N}_.-]+\\s*}}")) {
                    String path=template.substring(2,template.length()-2).strip();
                    output.set("endValue",GraphOps.read(context,path));
                }
            }
            case "knowledge" -> note = knowledge(node, context, output);
            case "classify" -> {
                note = classify(node, context.path("text").asText());
                output.put("category", note);
            }
            case "branch" -> {
                boolean yes = branch(node, context);
                port = yes ? "yes" : "no";
                note = yes ? "命中「是」分支" : "命中「否」分支";
            }
            case "merge" -> {
                String mode = GraphOps.field(node, "separator");
                List<String> texts = new ArrayList<>(parts.size());
                for (JsonNode part : parts) {
                    String text = part.path("text").asText();
                    texts.add(mode.equals("bullet") ? "• " + text : text);
                }
                output.put("text", String.join(mode.equals("paragraph") ? "\n\n" : "\n", texts));
                note = "合并 " + texts.size() + " 路";
            }
            case "variable" -> {
                String key = GraphOps.field(node, "key");
                if (!VARIABLE.matcher(key).matches() || RESERVED.contains(key)) throw badConfig("变量名无效。");
                String scope = node.path("config").path("scope").asText("workflow");
                String template = GraphOps.field(node, "value");
                if ("workflow".equals(scope)) {
                    AgentScopes.write(output, "vars", key, J.tree(GraphOps.expand(template, context)), ordinal);
                    note = "vars." + key;
                } else {
                    AgentScopes.write(output, scope, key, GraphOps.scopeValue(template, context), ordinal);
                    note = scope + "." + key;
                }
            }
            case "text" -> {
                String source = expandField(node, "source", context);
                String result = switch (GraphOps.field(node, "operation")) {
                    case "orderId" -> orderId(source);
                    case "lines" -> lines(source);
                    default -> SPACES.matcher(GraphOps.trim(source)).replaceAll(" ");
                };
                output.put("text", result);
            }
            case "tool" -> note = tool(node, context, output);
            default -> throw new ApiError(422, "INTERNAL_ERROR", "此节点需要专用处理器。");
        }
        GraphOps.outputLimit(output);
        return new GraphOps.Step(output, port, note);
    }

    private static String expandField(JsonNode node, String key, JsonNode context) {
        return GraphOps.expand(GraphOps.field(node, key), context);
    }

    private static ApiError badConfig(String message) {
        return new ApiError(422, "NODE_CONFIG_INVALID", message);
    }

    private static String knowledge(JsonNode node, JsonNode context, ObjectNode output) {
        String query = expandField(node, "query", context).toLowerCase(Locale.ROOT);
        String collection = GraphOps.field(node, "collection");
        int bestScore = 0;
        JsonNode best = null;
        for (JsonNode doc : GraphOps.FIXTURES.path("knowledge").path(collection)) {
            int score = 0;
            for (JsonNode k : doc.path("keywords")) {
                if (query.contains(k.textValue())) score++;
            }
            if (score > bestScore) {
                best = doc;
                bestScore = score;
            }
        }
        output.put("reference", best == null ? "" : best.get("title").textValue());
        output.put("text", best == null ? "示例知识库未找到相关条目，请补充问题或联系人工客服。" : best.get("text").textValue());
        return best == null ? "未命中" : "命中 1 条资料";
    }

    private static List<String> tokens(String text) {
        return KEYWORDS.splitAsStream(text)
                .map(GraphOps::trim)
                .filter(s -> !s.isEmpty())
                .map(s -> s.toLowerCase(Locale.ROOT))
                .toList();
    }

    private static String classify(JsonNode node, String text) {
        String lower = text.toLowerCase(Locale.ROOT);
        for (String line : GraphOps.field(node, "rules").split("\n")) {
            if (GraphOps.trim(line).isEmpty()) continue;
            Matcher separator = RULE_EQUALS.matcher(line);
            if (!separator.find() || separator.start() == 0) throw badConfig("每条分类规则应写成「分类 = 关键词, 关键词」。");
            List<String> keys = tokens(line.substring(separator.end()));
            if (keys.isEmpty()) throw badConfig("每条分类规则应写成「分类 = 关键词, 关键词」。");
            if (keys.stream().anyMatch(lower::contains)) return GraphOps.trim(line.substring(0, separator.start()));
        }
        return GraphOps.field(node, "fallback");
    }

    private static boolean branch(JsonNode node, JsonNode context) {
        String field = GraphOps.field(node, "field"), op = GraphOps.field(node, "operator");
        JsonNode value = GraphOps.read(context, field);
        if (value == null && !op.equals("exists"))
            throw new ApiError(422, "NODE_INPUT_MISSING", "找不到判断字段「" + field + "」。").at(field);
        String text = "";
        if (value != null && !value.isNull()) {
            text = value.isObject() ? "[object Object]" : GraphOps.asText(value);
        }
        String lower = text.toLowerCase(Locale.ROOT);
        String match = GraphOps.field(node, "match");
        return switch (op) {
            case "exists" -> !GraphOps.trim(lower).isEmpty();
            case "equals" -> lower.equals(GraphOps.trim(match).toLowerCase(Locale.ROOT));
            default -> tokens(match).stream().anyMatch(lower::contains);
        };
    }

    private static String orderId(String source) {
        Matcher m = ORDER.matcher(source);
        String order = "";
        while (m.find()) {
            String next = m.group().toUpperCase(Locale.ROOT);
            if (!order.isEmpty() && !order.equals(next)) return "";
            order = next;
        }
        return order;
    }

    private static String lines(String source) {
        List<String> result = new ArrayList<>();
        int start = 0;
        for (int i = 0; i < source.length(); i++) {
            if ("。！？.!?".indexOf(source.charAt(i)) < 0) continue;
            result.add(source.substring(start, i + 1));
            while (i + 1 < source.length() && GraphOps.white(source.charAt(i + 1))) i++;
            start = i + 1;
        }
        if (start < source.length()) result.add(source.substring(start));
        return String.join("\n", result);
    }

    private static String tool(JsonNode node, JsonNode context, ObjectNode output) {
        String arg = expandField(node, "argument", context);
        ObjectNode record = GraphOps.F.objectNode();
        String text, name;
        switch (GraphOps.field(node, "tool")) {
            case "hours" -> {
                record.put("store", "南山店").put("hours", "周一至周六 10:00–18:00");
                text = "南山店营业时间为周一至周六 10:00–18:00。";
                name = "get_store_hours";
            }
            case "length" -> {
                int count = arg.codePointCount(0, arg.length());
                record.put("count", count);
                text = Integer.toString(count);
                name = "count_characters";
            }
            default -> {
                String id = orderId(arg);
                JsonNode found = GraphOps.FIXTURES.path("orders").get(id);
                record.put("orderId", id).put("found", found != null);
                if (found != null) {
                    record.setAll((ObjectNode) found);
                    text = "订单 " + id + " " + found.get("status").textValue() + "，" + found.get("detail").textValue();
                } else {
                    text = id.isEmpty() ? "请提供订单号，例如 A1024。" : "未找到订单 " + id + "，请核对订单号。";
                }
                name = "lookup_order";
            }
        }
        output.set("toolResult", record);
        output.put("text", text);
        return name;
    }
}

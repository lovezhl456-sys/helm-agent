package local.modelui.workflow;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import dev.toolcall.compat.DispatchChecks;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.function.BiConsumer;
import java.util.function.UnaryOperator;
import java.util.regex.Pattern;
import local.modelui.core.ApiError;

/** 画布保存时检查规则自身。引用值在执行时才从实际到达的上游读取。 */
public final class ToolPolicyConfig {
    private static final Pattern PART = Pattern.compile("[-\\p{L}\\p{N}_]+");
    private static final Set<String> RESERVED = Set.of("__proto__", "prototype", "constructor");
    private static final Set<String> TRIGGERS = Set.of("missingCall","invalidArguments","unavailable");
    private ToolPolicyConfig() {}

    private static ApiError invalid(String field,String id,String message) {
        return new ApiError(422,"GRAPH_INVALID",message).at(field).node(id);
    }

    static void modelOptions(JsonNode raw,ObjectNode config,String type,String field,String id) {
        if (!raw.has("backupTriggers") && !raw.has("allowFencedExamples")) return;
        if (!"llm".equals(type) || !"strict".equals(config.path("toolCallMode").asText()))
            throw invalid(field,id,"备用触发条件和技术示例仅可用于严格模式的大模型。");
        if (raw.has("allowFencedExamples")) {
            if (!raw.get("allowFencedExamples").isBoolean() || !raw.get("allowFencedExamples").booleanValue()
                    || !config.path("mcpTools").isEmpty() || config.has("toolPolicy") || config.has("requiredTool"))
                throw invalid(field+".allowFencedExamples",id,"仅无工具的技术讲解可显式放行完整代码示例。");
            config.put("allowFencedExamples",true);
        }
        if (!raw.has("backupTriggers")) return;
        var extra=raw.get("backupTriggers");
        String path=field+".backupTriggers";
        if (!config.has("backupModelId") || !extra.isArray() || extra.isEmpty() || extra.size()>TRIGGERS.size())
            throw invalid(path,id,"请先选择备用模型，并指定有效的切换条件。");
        var seen=new HashSet<String>();
        for (var option:extra) {
            String value=option.asText("");
            if (!TRIGGERS.contains(value) || !seen.add(value))
                throw invalid(path,id,"切换条件无效或重复。");
            if ("missingCall".equals(value) && !config.has("toolPolicy"))
                throw invalid(path,id,"漏调切换需要明确要求执行工具。");
            if ("invalidArguments".equals(value) && config.path("mcpTools").isEmpty())
                throw invalid(path,id,"参数错误切换需要绑定 MCP 工具。");
        }
        config.set("backupTriggers",extra.deepCopy());
    }

    static int validate(JsonNode policy, JsonNode tools, String field, String id) {
        int count=0;
        if (policy.has("lockReply")) {
            if (!"receipt".equals(policy.path("mode").asText()) || !policy.get("lockReply").isBoolean()
                    || !policy.get("lockReply").booleanValue())
                throw invalid(field+".lockReply",id,"只有校验业务回执时可锁定最终答复。");
            count++;
        }
        var matches=policy.path("match");
        if (policy.has("match")) {
            if (!matches.isObject() || matches.isEmpty() || matches.size()>16)
                throw invalid(field+".match",id,"请输入 1 至 16 组参数和来源。");
            for (var entry:matches.properties()) {
                if (!DispatchChecks.validPointer(entry.getKey()) || !source(entry.getValue()))
                    throw invalid(field+".match",id,"参数路径须为 JSON 指针，来源须为有效的工作流字段路径。");
            }
            count++;
        }
        var objects=policy.path("objects");
        if (policy.has("objects")) {
            String pointer=objects.path("path").textValue();
            if (!"required".equals(policy.path("mode").asText()) || !objects.isObject() || objects.size()!=2
                    || !DispatchChecks.validPointer(pointer) || !source(objects.path("source")) || matches.has(pointer))
                throw invalid(field+".objects",id,"请指定单批对象编号的参数路径和数组来源，勿与固定参数重复。");
            count++;
        }
        if (policy.has("operation")) {
            operation(policy,tools,field+".operation",id);
            count++;
        }
        if (policy.has("authorization")) {
            authorization(policy,tools,field+".authorization",id);
            count++;
        }
        return count;
    }

    private static boolean source(JsonNode node) {
        if (!node.isTextual() || node.textValue().length()>256) return false;
        var parts=node.textValue().split("\\.",-1);
        if ("nodes".equals(parts[0]) && parts.length<3) return false;
        for (var part:parts) if (!PART.matcher(part).matches() || RESERVED.contains(part)) return false;
        return true;
    }

    private static boolean label(JsonNode value) {
        return value.isTextual() && !value.textValue().isEmpty() && value.textValue().length()<=128
                && value.textValue().equals(GraphOps.trim(value.textValue()));
    }

    private static void operation(JsonNode policy,JsonNode tools,String field,String id) {
        var op=policy.path("operation");
        String pointer=op.path("keyPath").textValue();
        if (!op.isObject() || op.size()!=(op.has("status")?2:1) || !DispatchChecks.validPointer(pointer))
            throw invalid(field,id,"请为业务操作指定有效的业务键路径。");
        if (policy.has("objects")) {
            if (!pointer.equals(policy.at("/objects/path").textValue()))
                throw invalid(field,id,"批量业务键应使用逐项核对的对象编号。");
        } else if (!policy.path("match").has(pointer) || policy.path("batchSize").asInt(1)!=1) {
            throw invalid(field,id,"单笔业务键须绑定到来源字段，且只允许执行一笔。");
        }
        if (tools.size()!=(op.has("status")?2:1))
            throw invalid(field,id,"只能选择一个业务工具和可选的同服务状态查询工具。");
        if (!op.has("status")) return;
        var status=op.path("status");
        var key=status.path("keyPath").asText("");
        var state=status.path("statePath").asText("");
        if (!status.isObject() || status.size()!=5 || !contains(tools,status.path("tool"))
                || !tools.get(0).asText().split("/",2)[0].equals(tools.get(1).asText().split("/",2)[0])
                || !status.path("argument").asText("").matches("[A-Za-z_][A-Za-z0-9_]{0,63}")
                || !DispatchChecks.validPointer(key) || !DispatchChecks.validPointer(state) || key.equals(state)
                || !key.startsWith("/structuredContent/") || !state.startsWith("/structuredContent/") || !label(status.path("success")))
            throw invalid(field+".status",id,"请核对同服务只读工具、查询参数、业务键、状态路径和成功值。");
    }

    private static boolean contains(JsonNode list,JsonNode key) {
        for (var item:list) if (item.equals(key)) return true;
        return false;
    }

    private static void authorization(JsonNode policy,JsonNode tools,String field,String id) {
        var auth=policy.path("authorization");
        var rules=auth.path("rules");
        if (!auth.isObject() || auth.size()!=2 || !source(auth.path("source"))
                || !rules.isArray() || rules.isEmpty() || rules.size()>16)
            throw invalid(field,id,"动态授权须提供来源和 1 至 16 条规则。");
        var values=new HashSet<String>();
        for (var rule:rules) {
            var refs=rule.path("tools");
            if (!rule.isObject() || rule.size()!=2 || !label(rule.path("value"))
                    || !values.add(rule.get("value").textValue()) || !GraphOps.validRefs(refs) || refs.isEmpty())
                throw invalid(field,id,"授权值必须唯一，每个授权值须选择业务工具。");
            for (var ref:refs) {
                if (!contains(tools,ref) || ref.equals(policy.at("/operation/status/tool")))
                    throw invalid(field,id,"只能授权已绑定的业务工具，不可选用专用查询工具。");
            }
        }
    }

    static void sources(JsonNode policy, BiConsumer<String,JsonNode> sink) {
        for (var pair:policy.path("match").properties()) sink.accept("toolPolicy.match."+pair.getKey(),pair.getValue());
        for (String key:List.of("objects","authorization"))
            if (policy.has(key)) sink.accept("toolPolicy."+key+".source",policy.path(key).path("source"));
    }

    public static void remap(JsonNode policy, UnaryOperator<String> rename) {
        if (policy.path("match") instanceof ObjectNode fields)
            for (var pair:fields.properties()) fields.put(pair.getKey(),rename.apply(pair.getValue().asText()));
        for (String key:List.of("objects","authorization"))
            if (policy.path(key) instanceof ObjectNode rule) rule.put("source",rename.apply(rule.path("source").asText()));
    }
}

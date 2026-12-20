package local.modelui.workflow;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.HashSet;
import java.util.Set;
import local.modelui.core.ApiError;
import local.modelui.core.J;

/** 保留画布绑定的 JSON 类型，错误路径可直接在节点日志中定位。 */
public final class NodeFields {
    private static final Set<String> TYPES = Set.of("object","array","string","number","integer","boolean");
    private static final Set<String> KEYS = Set.of("type","properties","items","required","description","additionalProperties");
    private static final Set<String> RESERVED = Set.of("__proto__","constructor","prototype");

    private NodeFields() {}

    static boolean name(String key) {
        return key != null && key.matches("[\\p{L}_][\\p{L}\\p{N}_-]{0,95}") && !RESERVED.contains(key);
    }

    public static void checkSchema(JsonNode schema) {
        inspect(schema,"$",0,new int[]{0});
    }

    private static ApiError schemaError(String path, String message) {
        return new ApiError(422,"FIELD_SCHEMA_INVALID",path+" "+message).at(path);
    }

    private static void inspect(JsonNode schema,String path,int depth,int[] count) {
        if (depth>12 || ++count[0]>256) throw schemaError(path,"字段树过大。");
        if (schema==null || !schema.isObject() || !TYPES.contains(schema.path("type").asText("")))
            throw schemaError(path,"需要指定有效的字段类型。");
        for (var key:schema.properties()) if (!KEYS.contains(key.getKey()))
            throw schemaError(path,"不支持约束 "+key.getKey());
        if (schema.has("description") && !schema.path("description").isTextual()) throw schemaError(path,"说明应为文本。");
        String type=schema.path("type").asText();
        if (!type.equals("object") && (schema.has("properties") || schema.has("required") || schema.has("additionalProperties")))
            throw schemaError(path,"只有对象可以定义子字段。");
        if (!type.equals("array") && schema.has("items")) throw schemaError(path,"只有数组可以定义元素。");
        if (type.equals("array")) inspect(schema.get("items"),path+"[]",depth+1,count);
        if (!type.equals("object")) return;
        JsonNode props=schema.path("properties"), required=schema.path("required");
        if (!props.isObject() || (!required.isMissingNode() && !required.isArray()) ||
            (schema.has("additionalProperties") && !schema.path("additionalProperties").isBoolean()))
            throw schemaError(path,"请检查对象字段及必填列表。");
        Set<String> seen=new HashSet<>();
        for (JsonNode k:required) if (!k.isTextual() || !props.has(k.asText()) || !seen.add(k.asText()))
            throw schemaError(path,"必填列表引用了重复或不存在的字段。");
        for (var entry:props.properties()) {
            if (!name(entry.getKey())) throw schemaError(path,"字段名无效："+entry.getKey());
            inspect(entry.getValue(),path+"."+entry.getKey(),depth+1,count);
        }
    }

    public static void validate(JsonNode schema, JsonNode value,String path) {
        String type=schema.path("type").asText();
        boolean valid=value!=null && switch(type) {
            case "string" -> value.isTextual();
            case "boolean" -> value.isBoolean();
            case "integer" -> value.isIntegralNumber() || (value.isFloatingPointNumber() && value.decimalValue().stripTrailingZeros().scale()<=0);
            case "number" -> value.isNumber();
            case "array" -> value.isArray();
            case "object" -> value.isObject();
            default -> false;
        };
        if (!valid) throw mismatch(path,"期望类型 "+type);
        if (value.isArray()) {
            for (int i=0;i<value.size();i++) validate(schema.path("items"),value.get(i),path+"["+i+"]");
        } else if (value.isObject()) {
            for (JsonNode key:schema.path("required")) if (!value.has(key.asText()))
                throw mismatch(path+"."+key.asText(),"缺少必填字段");
            for (var e:value.properties()) {
                JsonNode child=schema.path("properties").get(e.getKey());
                if (child!=null) validate(child,e.getValue(),path+"."+e.getKey());
                else if (!schema.path("additionalProperties").asBoolean(true)) throw mismatch(path+"."+e.getKey(),"未声明的字段");
            }
        }
    }

    private static ApiError mismatch(String path,String message) {
        return new ApiError(422,"FIELD_VALUE_INVALID",path+" "+message).at(path);
    }

    public static boolean strictCompatible(JsonNode schema) {
        if ("array".equals(schema.path("type").asText())) return strictCompatible(schema.path("items"));
        if (!"object".equals(schema.path("type").asText())) return true;
        if (schema.path("additionalProperties").asBoolean(true) ||
                schema.path("properties").size()!=schema.path("required").size()) return false;
        for (JsonNode field:schema.path("properties")) if (!strictCompatible(field)) return false;
        return true;
    }

    // 只带入本节点实际引用且本次确实走过的祖先节点字段，历史输出不会递归套入下一步日志。
    public static void attachSources(JsonNode node,JsonNode graph,java.util.Map<String,JsonNode> values,Set<String> taken,ObjectNode context) {
        var refs=SourceValidation.references(node);
        if (refs.isEmpty()) return;
        var ancestors=ancestors(node,graph,taken);
        ObjectNode sources=context.putObject("nodes");
        for (var ref:refs) {
            String[] path=ref.path().split("\\.",3);
            if(path.length<3 || !ancestors.contains(path[1])) continue;
            JsonNode source=values.get(path[1]);
            if(source==null) continue;
            String field=path[2].split("\\.",2)[0];
            if(source.has(field)) sources.withObjectProperty(path[1]).set(field,source.get(field));
        }
    }

    public static Set<String> ancestors(JsonNode node,JsonNode graph,Set<String> taken) {
        var ancestors=new HashSet<String>();
        var frontier=new java.util.ArrayDeque<String>();
        frontier.add(node.path("id").asText());
        while (!frontier.isEmpty()) {
            String current=frontier.removeFirst();
            for (JsonNode edge:graph.path("edges")) {
                String source=edge.path("from").asText();
                if (edge.path("to").asText().equals(current) && taken.contains(edge.path("id").asText()) && ancestors.add(source))
                    frontier.add(source);
            }
        }
        return ancestors;
    }

    public static ObjectNode bind(JsonNode bindings, JsonNode context) {
        ObjectNode values=J.obj();
        if (bindings==null || bindings.isMissingNode()) return values;
        if (!bindings.isObject()) throw schemaError("bindings","输入映射应为对象。");
        for (var e:bindings.properties()) {
            JsonNode ref=e.getValue();
            JsonNode value=switch(ref.path("source").asText()) {
                case "literal" -> ref.get("value");
                case "variable" -> GraphOps.read(context,ref.path("path").asText());
                default -> null;
            };
            if (value==null) throw mismatch("bindings."+e.getKey(),"无法解析输入 "+ref.path("path").asText());
            values.set(e.getKey(),value.deepCopy());
        }
        return values;
    }
}

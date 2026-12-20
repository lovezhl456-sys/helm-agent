package local.modelui.workflow;

import com.fasterxml.jackson.databind.JsonNode;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;
import local.modelui.core.ApiError;
import local.modelui.core.J;

/** 在提交前检查带节点编号的引用；草稿可以暂时断线，动态结果在执行时再检查。 */
public final class SourceValidation {
    private SourceValidation() {}
    private static final Pattern SLOT=Pattern.compile("\\{\\{[\\p{IsWhite_Space}\\uFEFF]*(nodes\\.[\\p{L}\\p{N}_.-]*)[\\p{IsWhite_Space}\\uFEFF]*}}");
    public record Reference(String field,String path) {}

    public static List<Reference> references(JsonNode node) {
        String type=node.path("type").asText();
        JsonNode config=node.path("config");
        List<Reference> refs=new ArrayList<>();
        List<String> templates=switch(type){
            case "llm" -> List.of("instruction","template");
            case "end","prompt","flowOutput" -> List.of("template");
            case "human" -> List.of("message");
            case "knowledge","recall" -> List.of("query");
            case "tool" -> List.of("argument");
            case "flowSlot","flowInput" -> List.of("inputTemplate");
            case "variable" -> List.of("value");
            case "text" -> List.of("source");
            default -> List.of();
        };
        for(String field:templates){
            var match=SLOT.matcher(config.path(field).asText(""));
            while(match.find())refs.add(new Reference(field,match.group(1)));
        }
        if(type.equals("branch"))addPath(refs,"field",config.path("field"));
        if(type.equals("llm"))ToolPolicyConfig.sources(config.path("toolPolicy"),
                (field,path)->addPath(refs,field,path));
        if(type.equals("api")||type.equals("function")){
            for(var entry:config.path("bindings").properties()){
                JsonNode binding=entry.getValue();
                if("variable".equals(binding.path("source").asText()))
                    addPath(refs,"bindings."+entry.getKey()+".path",binding.path("path"));
            }
        }
        return refs;
    }
    private static void addPath(List<Reference> refs,String field,JsonNode value){
        String path=GraphOps.trim(value.asText(""));
        if(path.startsWith("nodes."))refs.add(new Reference(field,path));
    }

    static void check(JsonNode graph){
        Map<String,JsonNode> nodes=new HashMap<>();
        Map<String,List<String>> parents=new HashMap<>(),children=new HashMap<>();
        String start="";
        for(JsonNode node:graph.path("nodes")){
            String id=node.path("id").asText();nodes.put(id,node);
            if(node.path("type").asText().equals("start"))start=id;
        }
        for(JsonNode edge:graph.path("edges")){
            String from=edge.path("from").asText(),to=edge.path("to").asText();
            parents.computeIfAbsent(to,k->new ArrayList<>()).add(from);
            children.computeIfAbsent(from,k->new ArrayList<>()).add(to);
        }
        Set<String> reachable=walk(start,children);
        int ordinal=0;
        for(JsonNode node:graph.path("nodes")){
            String nodeId=node.path("id").asText(), fieldPrefix="graph.nodes["+ordinal+++"].config.";
            List<Reference> refs=references(node);
            if(refs.isEmpty())continue;
            Set<String> before=walk(nodeId,parents);
            before.remove(nodeId);
            for(Reference ref:refs){
                String[] path=ref.path().split("\\.",-1);
                String reason=null;
                if(path.length<3||Arrays.stream(path).anyMatch(String::isEmpty))reason="节点字段路径不完整";
                else if(!reachable.contains(path[1])||!before.contains(path[1]))reason="来源节点不是从开始节点可达的上游";
                else if(!defined(nodes.get(path[1]),path))reason="上游输出定义中没有此字段路径";
                if(reason!=null)throw new ApiError(422,"NODE_SOURCE_INVALID",reason+"："+ref.path())
                    .node(nodeId).at(fieldPrefix+ref.field()).detail("reference",J.tree(ref.path()));
            }
        }
    }
    private static Set<String> walk(String from,Map<String,List<String>> edges) {
        Set<String> seen=new HashSet<>();
        ArrayDeque<String> pending=new ArrayDeque<>();
        pending.add(from);seen.add(from);
        while(!pending.isEmpty())
            for(String next:edges.getOrDefault(pending.removeFirst(),List.of()))
                if(seen.add(next))pending.addLast(next);
        return seen;
    }
    static boolean defined(JsonNode source,String[] path) {
        if(!"llm".equals(source.path("type").asText()) || !path[2].equals("structured"))return true;
        JsonNode config=source.path("config");
        if(!"structured".equals(config.path("format").asText()))return false;
        JsonNode schema=config.path("outputSchema");
        for(int i=3;i<path.length;i++){
            if(schema.path("type").asText().equals("array")){
                if(!path[i].matches("\\+?[0-9]+"))return false;
                try{Integer.parseInt(path[i]);}catch(NumberFormatException tooLarge){return false;}
                schema=schema.path("items");
            }else if(schema.path("type").asText().equals("object")){
                JsonNode child=schema.path("properties").get(path[i]);
                if(child==null)return schema.path("additionalProperties").asBoolean(true);
                schema=child;
            }else return false;
        }
        return true;
    }
}

package local.modelui.agent;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.workflow.GraphOps;

/** 重新绑定资源时，以最后一次生成的图为共同基线，保留画布作者的编辑。 */
final class AgentGraphEdits {
    private AgentGraphEdits() {}

    static ObjectNode merge(JsonNode base, JsonNode canvas, ObjectNode generated) {
        if (base.equals(canvas)) return generated;
        ObjectNode result=generated.deepCopy();
        result.set("name",value(base.get("name"),canvas.get("name"),generated.get("name"),"工作流名称"));
        Set<String> nodes=new HashSet<>();
        for (String section:List.of("nodes","edges")) {
            var original=index(base.path(section));
            var edited=index(canvas.path(section));
            var fresh=index(generated.path(section));
            var entries=result.putArray(section);
            var ids=new LinkedHashSet<>(fresh.keySet());
            ids.addAll(edited.keySet());
            for(String id:ids){
                JsonNode before=original.get(id), after=edited.get(id), incoming=fresh.get(id);
                // 解绑流程会移除其生成节点，作者在画布中删除的连线也不会复活。
                if(before!=null && (after==null || incoming==null))continue;
                JsonNode item=value(before,after,incoming,id);
                if(section.equals("edges") && (!nodes.contains(item.path("from").asText()) || !nodes.contains(item.path("to").asText())))continue;
                entries.add(item);
                if(section.equals("nodes"))nodes.add(id);
            }
        }
        return GraphOps.parse(result);
    }

    private static Map<String,JsonNode> index(JsonNode entries) {
        var result=new LinkedHashMap<String,JsonNode>();
        for(JsonNode item:entries)result.put(item.path("id").asText(),item);
        return result;
    }

    private static JsonNode value(JsonNode base, JsonNode canvas, JsonNode generated, String path) {
        if(Objects.equals(canvas,base) || Objects.equals(canvas,generated))return generated;
        if(Objects.equals(generated,base))return canvas;
        if(base!=null && base.isObject() && canvas!=null && canvas.isObject() && generated!=null && generated.isObject()){
            ObjectNode out=J.obj();
            var keys=new LinkedHashSet<String>();
            generated.fieldNames().forEachRemaining(keys::add);
            canvas.fieldNames().forEachRemaining(keys::add);
            for(String key:keys){
                JsonNode field=value(base.get(key),canvas.get(key),generated.get(key),path+"."+key);
                if(field!=null)out.set(key,field);
            }
            return out;
        }
        throw new ApiError(409,"AGENT_CANVAS_MERGE_CONFLICT","资源更新与画布同时修改了「"+path+"」，请核对主画布或显式同步公共模板。");
    }
}

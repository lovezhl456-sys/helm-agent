package local.modelui.quality.data;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import java.util.List;
import java.util.Map;
import java.util.Set;
import local.modelui.core.J;

import static local.modelui.quality.data.QualityData.text;

/** 模型只提出证据位置。通过编号、可选字段路径和原值回查本轮只读快照后才采信。 */
public final class QualityInspectionEvidence {
    private QualityInspectionEvidence() {}

    private static final Set<String> IDS=Set.of("nodeId","edgeId","callId","operationId","outcomeId","evidenceId");
    private static final Set<String> RELATED_IDS=Set.of("nodeId","callId","operationId","outcomeId","evidenceId");
    private static final Set<String> FIELDS=Set.of("runId","turnId","nodeId","edgeId","callId","operationId",
            "outcomeId","evidenceId","message","index","path","value");

    private static JsonNode unique(JsonNode rows,String key,String id){
        JsonNode found=null;
        for(var row:rows)if(id.equals(text(row,key))){
            if(found!=null)return null;
            found=row;
        }
        return found;
    }
    private static boolean sameRound(JsonNode turn,JsonNode row){
        return (!row.has("runId")||turn.path("runId").equals(row.get("runId")))
            &&(!row.has("turnId")||turn.path("turnId").equals(row.get("turnId")));
    }
    private static boolean matches(JsonNode turn,JsonNode ref){
        if(!sameRound(turn,ref))return false;
        JsonNode target=null;
        if(ref.has("message")){
            if(IDS.stream().anyMatch(ref::has))return false;
            if("input".equals(text(ref,"message"))&&!ref.has("index"))target=turn.get("input");
            else if("output".equals(text(ref,"message"))){
                if(ref.has("index")&&(!ref.get("index").isIntegralNumber()||!ref.get("index").canConvertToInt()))return false;
                target=turn.path("outputs").get(ref.path("index").asInt(0));
            }
            if(target==null||target.isNull()||target.isTextual()&&target.asText().isBlank())return false;
        }else if(ref.has("index"))return false;
        for(String k:IDS)if(ref.has(k)&&(!ref.get(k).isTextual()||text(ref,k).isEmpty()))return false;
        if(ref.has("nodeId")){
            var step=unique(turn.path("steps"),"nodeId",text(ref,"nodeId"));
            if(step==null||Set.of("skipped","pending","not_reached").contains(text(step,"status")))return false;
            if(target==null)target=step;
        }
        if(ref.has("edgeId")){
            boolean taken=false;
            for(var edge:turn.path("edges"))if(edge.equals(ref.get("edgeId")))taken=true;
            if(!taken)return false;
            if(target==null)target=ref.get("edgeId");
        }
        if(ref.has("callId")){
            var call=unique(turn.path("calls"),"callId",text(ref,"callId"));
            if(call==null||ref.has("nodeId")&&!ref.get("nodeId").equals(call.path("nodeId")))return false;
            target=call;
        }
        for(String key:List.of("outcomeId","operationId","evidenceId"))if(ref.has(key)){
            var result=unique(turn.path("outcomes"),key,text(ref,key));
            if(result==null)return false;
            for(String k:List.of("nodeId","callId","outcomeId","operationId","evidenceId"))
                if(ref.has(k)&&!ref.get(k).equals(result.path(k)))return false;
            target=result;
        }
        if(target==null)return false;
        if(!ref.has("path"))return !ref.has("value");
        if(!ref.path("path").isTextual()||text(ref,"path").isEmpty()||!ref.hasNonNull("value"))return false;
        try{
            var value=QualityData.at(target,text(ref,"path"));
            return value.isValueNode()&&value.equals(ref.get("value"))&&(!value.isTextual()||!value.asText().isBlank());
        }catch(IllegalArgumentException invalid){return false;}
    }
    public static ArrayNode verified(JsonNode turn,JsonNode judgment){
        var references=J.arr();
        if(!sameRound(turn,judgment))return references;
        for(String key:List.of("evidence","evidenceRefs")){
            if(!judgment.has(key))continue;
            var value=judgment.get(key);
            var rows=value.isArray()?value:J.arr(value);
            if(rows.isEmpty())return J.arr();
            for(var ref:rows){
                if(!ref.isObject()||!FIELDS.containsAll(ref.propertyStream().map(Map.Entry::getKey).toList()))return J.arr();
                for(String field:IDS)if(ref.has(field)&&judgment.hasNonNull(field)&&!text(judgment,field).isBlank()
                        &&!ref.get(field).equals(judgment.get(field)))return J.arr();
                if(!matches(turn,ref))return J.arr();
                // 同一轮的两个真实编号也可能互相矛盾，例如把 A 节点的调用归到 B 节点。
                if(RELATED_IDS.stream().anyMatch(ref::has)){
                    var combined=J.obj();
                    for(String id:RELATED_IDS){
                        if(ref.has(id))combined.set(id,ref.get(id));
                        else if(!text(judgment,id).isEmpty())combined.set(id,judgment.get(id));
                    }
                    if(!matches(turn,combined))return J.arr();
                }
                var source=J.obj("runId",turn.get("runId"),"turnId",turn.get("turnId"));
                for(String field:IDS)if(ref.has(field))source.set(field,ref.get(field));
                for(String field:List.of("message","index","path"))if(ref.has(field))source.set(field,ref.get(field));
                references.add(source);
            }
        }
        // 结论指向的节点、操作号等必须属于本轮，即便实际引用的是输入或答复。
        var location=J.obj();
        for(String field:IDS)if(!text(judgment,field).isBlank())location.set(field,judgment.get(field));
        if(!location.isEmpty()&&!matches(turn,location))return J.arr();
        return references;
    }
    public static boolean verifiedPass(String run,JsonNode list){
        if(!list.isArray()||list.isEmpty())return false;
        for(var row:list){
            if(!run.equals(text(row,"runId"))||!row.hasNonNull("turnId"))return false;
            if(!Set.of("input","output").contains(text(row,"message"))&&IDS.stream().noneMatch(row::hasNonNull))return false;
        }
        return true;
    }
}

package local.modelui.quality.release;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.StringJoiner;
import java.util.TreeSet;
import local.modelui.access.QualityEvidencePolicy;
import local.modelui.core.J;
import local.modelui.quality.data.RecoveryData;

import static local.modelui.quality.data.QualityData.text;

/** 与候选准入共用变更集合，只投影便于核对的配置文字。凭据、接口值和模型连接不进入版本页。 */
final class QualityVersionDiff {
    private QualityVersionDiff(){}
    private static final Map<String,String> FIELDS=Map.ofEntries(
        Map.entry("name","名称"),Map.entry("opening","开场白"),Map.entry("persona","人设"),
        Map.entry("personaModules","人设模块"),Map.entry("libraries","知识库"),Map.entry("tools","MCP 工具"),
        Map.entry("flows","业务流程"),Map.entry("preprocessors","预处理流程"),Map.entry("contentTags","内容标签"),
        Map.entry("modelId","模型"),Map.entry("reasoningEffort","推理强度"),Map.entry("fastMode","Fast 模式"),
        Map.entry("backupModelId","备用模型"),Map.entry("toolCallMode","工具调用模式"),Map.entry("toolPolicy","工具执行要求"),
        Map.entry("backupTriggers","额外切换条件"),Map.entry("allowFencedExamples","技术代码示例"),
        Map.entry("instruction","系统提示词"),Map.entry("template","提示模板"),Map.entry("format","输出格式"),
        Map.entry("apiRevision","接口修订"),Map.entry("apiId","接口"),Map.entry("functionVersion","函数版本"),
        Map.entry("functionId","函数"),Map.entry("libraryId","知识库"),Map.entry("mcpTools","工具"),
        Map.entry("topK","召回数量"),Map.entry("description","识别说明"),Map.entry("workflowId","业务流程"),
        Map.entry("message","确认文案"),Map.entry("field","字段"),Map.entry("intent","意图"),
        Map.entry("onError","失败处理"),Map.entry("bindings","参数绑定"),Map.entry("priority","优先级"),
        Map.entry("op","比较方式"),Map.entry("condition","条件"),Map.entry("outputSchema","输出结构"));
    private static final int LENGTH=360;
    private static String shortId(String id){return id.substring(0,Math.min(8,id.length()));}
    private static String label(String key){return FIELDS.getOrDefault(key,key);}

    private static String describe(JsonNode value){
        if(value==null||value.isMissingNode()||value.isNull())return "—";
        if(value.isBoolean())return value.asBoolean()?"开启":"关闭";
        if(value.isValueNode())return QualityEvidencePolicy.clean(value.asText());
        if(value.isArray()){
            var names=new StringJoiner("、");
            for(var entry:value){
                if(entry.isTextual())names.add(describe(entry));
                else if(entry.hasNonNull("workflowId"))names.add("流程 "+shortId(text(entry,"workflowId")));
                else names.add("配置 "+shortId(J.hash(entry)));
            }
            return value.isEmpty()?"未选择":names.toString();
        }
        return "配置 "+shortId(J.hash(value));
    }

    private static String nodeText(JsonNode release,JsonNode other,String id){
        var n=RecoveryData.node(release.path("graph"),id);
        if(n==null)return "—";
        var prior=RecoveryData.node(other.path("graph"),id);
        JsonNode cfg=n.path("config"),prev=prior==null?J.obj():prior.path("config");
        var parts=new StringJoiner(" · ");
        if(prior==null||!n.path("type").equals(prior.path("type")))parts.add(n.path("name").asText(id));
        var fields=new TreeSet<String>();
        cfg.fieldNames().forEachRemaining(fields::add);
        prev.fieldNames().forEachRemaining(fields::add);
        for(var key:fields){
            if("origin".equals(key)||cfg.path(key).equals(prev.path(key)))continue;
            var value=cfg.path(key);
            if("toolCallMode".equals(key)){
                parts.add(label(key)+" "+("strict".equals(value.asText())?"严格":"兼容"));
            }else if("toolPolicy".equals(key)){
                String policy=switch(value.path("mode").asText()){
                    case "required" -> value.has("batchSize")?"固定一批 "+value.path("batchSize").asInt()+" 次":"必须调用工具";
                    case "receipt" -> "校验业务回执 "+shortId(J.hash(value));
                    default -> "自动";
                };
                parts.add(label(key)+" "+policy);
                if(value.has("match"))parts.add("参数来源 "+value.path("match").size()+" 项");
                if(value.has("objects"))parts.add("核对批量对象");
                if(value.has("authorization"))parts.add("动态授权");
                if(value.has("operation"))parts.add(value.path("operation").has("status")?"业务防重与查证":"业务防重");
                if(value.has("lockReply"))parts.add("锁定最终答复");
            }else if(!FIELDS.containsKey(key)||Set.of("bindings","onError","condition","outputSchema").contains(key)){
                parts.add(label(key)+" "+(value.isMissingNode()?"—":"已设定 "+shortId(J.hash(value))));
            }else parts.add(label(key)+" "+describe(value));
        }
        var model=release.path("profile").path("nodes").path(id);
        if(!model.equals(other.path("profile").path("nodes").path(id))&&!model.isMissingNode())
            parts.add("运行模型 "+text(model,"id")+" · "+shortId(J.hash(model)));
        return parts.length()>0?parts.toString():"节点 "+shortId(J.hash(cfg));
    }

    private static String describe(JsonNode release,JsonNode other,JsonNode change){
        String node=text(change,"nodeId"),field=text(change,"fieldPath");
        if(change.path("configurationOnly").asBoolean()){
            var value=release.path("config").path(field);
            if(FIELDS.containsKey(field))return describe(value);
            return value.isMissingNode()?"—":"配置 "+shortId(J.hash(value));
        }
        if(change.hasNonNull("edgeId")){
            var edge=RecoveryData.find(release.path("graph").path("edges"),text(change,"edgeId"));
            if(edge==null)return "—";
            var route=edge.path("route");
            String kind=switch(text(route,"kind")){case "intent"->"意图";case "rule"->"规则";case "fallback"->"兜底";default->"连线";};
            var parts=new StringJoiner(" · ").add(kind+" "+text(edge,"from")+" → "+text(edge,"to"));
            for(String key:List.of("intent","description","priority","field","op"))
                if(route.hasNonNull(key))parts.add(label(key)+" "+describe(route.get(key)));
            if(route.hasNonNull("value"))parts.add("比较值 "+shortId(J.hash(route.get("value"))));
            return parts.toString();
        }
        if(Set.of("inputOrder","outputOrder").contains(field)){
            String end="inputOrder".equals(field)?"to":"from";
            var order=new StringJoiner(" → ");
            for(var edge:release.path("graph").path("edges"))if(node.equals(text(edge,end)))order.add(text(edge,"id"));
            return order.toString();
        }
        if("mcp".equals(text(change,"objectKind"))){
            String server=text(change,"resourceId"),name=text(change,"toolName");
            var current=RecoveryData.node(release.path("graph"),node);
            if(current!=null)for(var ref:current.path("config").path("mcpTools"))
                if(ref.asText().equals(server+"/"+name))return name+" · 修订 "+text(release.path("profile").path("mcpRevisions"),server);
            return "—";
        }
        return nodeText(release,other,node);
    }

    private static String clip(String text,int start){
        if(text.length()<=LENGTH)return text;
        start=Math.min(start,text.length()-LENGTH);
        if(start>0&&Character.isLowSurrogate(text.charAt(start)))start--;
        int end=Math.min(text.length(),start+LENGTH);
        if(Character.isHighSurrogate(text.charAt(end-1)))end--;
        return (start>0?"…":"")+text.substring(start,end)+(end<text.length()?"…":"");
    }

    static ObjectNode compare(ObjectNode base,ObjectNode target){
        var items=J.arr();
        if(base!=null)for(var change:QualityDrafts.comparison(base,target)){
            String field=text(change,"fieldPath");
            String title=change.path("configurationOnly").asBoolean()?label(field):text(change,"label");
            var row=items.addObject().put("label",QualityEvidencePolicy.clean(title));
            for(String key:List.of("operation","fieldPath","objectKind","nodeId","edgeId","configurationOnly","beforeRef","afterRef"))
                if(change.hasNonNull(key))row.set(key,change.get(key));
            String before=describe(base,target,change),after=describe(target,base,change);
            if(before.equals(after)){
                before+=" · "+shortId(text(change,"beforeRef").replace("sha256:",""));
                after+=" · "+shortId(text(change,"afterRef").replace("sha256:",""));
            }
            int match=0;
            while(match<Math.min(before.length(),after.length())&&before.charAt(match)==after.charAt(match))match++;
            int start=Math.max(0,match-80);
            row.put("before",clip(before,start)).put("after",clip(after,start))
                    .put("abbreviated",before.length()>LENGTH||after.length()>LENGTH);
        }
        return J.obj("baseReleaseId",base==null?null:base.get("releaseId"),
                "releaseId",target.get("releaseId"),"items",items,"total",items.size());
    }
}

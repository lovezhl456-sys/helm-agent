package local.modelui.quality.release;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.TreeSet;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import local.modelui.quality.data.QualityStore;
import local.modelui.quality.data.RecoveryData;
import local.modelui.quality.runtime.QualityRuntime;

import static local.modelui.quality.data.RecoveryData.digest;
import static local.modelui.quality.data.RecoveryData.entity;
import static local.modelui.quality.data.RecoveryData.missing;
import static local.modelui.quality.data.RecoveryData.required;
import static local.modelui.quality.data.RecoveryData.stale;

/** 从已保存的配置生成独立候选。所有快照均在服务器端重新读取，客户端不能提供图或执行配置。 */
public final class QualityDrafts {
    private QualityDrafts(){}

    public static ObjectNode build(Connection c,QualityRuntime q,ObjectNode body)throws SQLException {
        String a=Checks.uuid(required(body,"agentId"));
        String baseline=required(body,"baseReleaseId");
        if(!baseline.equals(QualityStore.require(c,"bindings",a).path("stableReleaseId").asText()))throw stale();
        var base=QualityStore.require(c,"releases",baseline);
        if(!a.equals(base.path("agentId").asText()))throw missing();
        var saved=new QualityReleases(q).checkedDraft(c,a,body);
        return freeze(c,q,base,saved,body,"draft");
    }

    public static boolean fullSnapshot(JsonNode candidate){
        String kind=candidate.path("sourceKind").asText();
        return "draft".equals(kind)||"restore".equals(kind);
    }

    static ObjectNode freeze(Connection c,QualityRuntime q,ObjectNode base,ObjectNode saved,ObjectNode body,String kind)throws SQLException{
        String a=required(base,"agentId"),baseline=required(base,"releaseId");
        var changes=comparison(base,saved);
        if(changes.isEmpty())throw new ApiError(409,"DRAFT_UNCHANGED","所选配置和稳定版相同，无需重复创建候选。");
        var proposal=digest(J.arr(baseline,saved.get("dependencyDigest")));
        // parent_id 的唯一约束保证一个构建任务只产生一份候选。同一稳定版可以有多份不同草稿。
        // 旧数据以稳定版 ID 为父键，仍可按原摘要幂等读回。
        String task=kind+"/"+proposal;
        var prior=Db.one(c,"SELECT id FROM quality_changes WHERE agent_id=? AND parent_id IN (?,?) "+
                "AND json_extract(doc,'$.sourceKind')=? AND json_extract(doc,'$.proposalDigest')=? LIMIT 1",
                a,task,baseline,kind,proposal);
        if(prior!=null)return receipt(RecoveryData.candidate(c,prior.path("id").asText()));
        var candidate=entity(a,"candidateId",task,"built");
        candidate.put("sourceKind",kind).put("baseReleaseId",baseline).put("requestedBy",TeamAccess.actor())
                .put("requestedAt",Db.stamp(Db.now())).put("proposalDigest",proposal).put("reason",body.path("reason").asText());
        for(String k:List.of("workflowId","workflowRevision","templateRevision","agentRevision","dependencyDigest"))
            candidate.set(k,saved.get(k));
        candidate.set("changes",changes);
        candidate.putArray("batchIds");
        saved.set("candidateId",candidate.get("candidateId"));
        saved.put("sourceKind",kind);
        if(saved.hasNonNull("restoreFromReleaseId"))candidate.set("restoreFromReleaseId",saved.get("restoreFromReleaseId"));
        var release=QualityReleases.candidate(c,base,(ObjectNode)saved.get("graph"),saved);
        candidate.set("releaseId",release.get("releaseId"));
        candidate.set("manifestDigest",release.get("manifestDigest"));
        candidate.set("validation",J.obj("valid",true,"nodeCount",release.path("graph").path("nodes").size()));
        return receipt(QualityStore.save(c,"changes",candidate));
    }

    private static ObjectNode receipt(JsonNode item){
        var result=J.obj();
        for(String key:List.of("agentId","candidateId","baseReleaseId","releaseId","manifestDigest","status","sourceKind","workflowRevision"))
            result.set(key,item.get(key));
        if(item.hasNonNull("restoreFromReleaseId"))result.set("restoreFromReleaseId",item.get("restoreFromReleaseId"));
        return result;
    }

    private static Map<String,JsonNode> byId(JsonNode nodes){
        var result=new LinkedHashMap<String,JsonNode>();
        for(var node:nodes)result.put(node.path("id").asText(),node);
        return result;
    }
    private static Set<String> keys(Map<String,JsonNode> left,Map<String,JsonNode> right){
        var keys=new LinkedHashSet<>(left.keySet());
        keys.addAll(right.keySet());return keys;
    }

    private static Map<String,List<String>> orderedEdges(JsonNode graph,String field){
        var byNode=new LinkedHashMap<String,List<String>>();
        for(var edge:graph.path("edges"))
            byNode.computeIfAbsent(edge.path(field).asText(),unused->new ArrayList<>()).add(edge.path("id").asText());
        return byNode;
    }

    // 只比较同一节点保留的边。入边顺序控制合并，出边顺序可能改变并行写入的执行序号。
    private static void compareOrder(ArrayNode changes,JsonNode base,JsonNode draft,Map<String,JsonNode> nodes,String field){
        var left=orderedEdges(base.path("graph"),field);
        var right=orderedEdges(draft.path("graph"),field);
        boolean input="to".equals(field);
        for(var entry:left.entrySet()){
            String id=entry.getKey();
            var before=entry.getValue();
            var after=right.getOrDefault(id,List.of());
            if(before.size()<2||after.size()<2||before.equals(after))continue;
            var both=new HashSet<>(before);
            both.retainAll(after);
            var original=before.stream().filter(both::contains).toList();
            var updated=after.stream().filter(both::contains).toList();
            if(original.equals(updated))continue;
            var node=nodes.get(id);
            String label=node.path("name").asText(id)+(input?" · 入边顺序":" · 出边顺序");
            changes.add(change("workflow",input?"inputOrder":"outputOrder",label,
                            J.copyTree(original),J.copyTree(updated))
                    .put("nodeId",id).put("nodeType",node.path("type").asText()));
        }
    }

    private static ObjectNode change(String kind,String field,String label,JsonNode before,JsonNode after){
        return J.obj("objectKind",kind,"fieldPath",field,"label",label,"removed",after==null,
                "operation",before==null?"新增":after==null?"移除":"修改",
                "beforeRef",before==null?null:digest(before),"afterRef",after==null?null:digest(after));
    }

    private static JsonNode executable(JsonNode node,JsonNode release){
        if(node==null)return null;
        ObjectNode config=node.path("config").isObject()?node.path("config").deepCopy():J.obj();
        // 单纯保存布局也会改变源流程修订，不把未改动的每一个分支都当作执行变更。
        if(config.get("origin") instanceof ObjectNode origin)origin.remove("revision");
        return J.arr(node.get("type"),config,release.path("profile").path("nodes").get(node.path("id").asText()));
    }

    private static void tools(ArrayNode changes,JsonNode base,JsonNode draft,String id,JsonNode previous,JsonNode current){
        Set<String> existing=new HashSet<>();
        if(previous!=null)for(var tool:previous.path("config").path("mcpTools"))existing.add(tool.asText());
        for(var tool:current.path("config").path("mcpTools")){
            String[] ref=tool.asText().split("/",2);
            String server=ref[0],name=ref[1];
            JsonNode before=base.path("profile").path("mcpPinned").path(server);
            JsonNode after=draft.path("profile").path("mcpPinned").path(server);
            if(existing.contains(tool.asText())&&before.equals(after))continue;
            JsonNode definition=RecoveryData.toolDefinition(after,name);
            if(definition==null)throw new ApiError(422,"MCP_TOOL_MISSING","候选中缺少目标工具。").node(id);
            changes.add(change("mcp","revision","工具 "+name,before.isMissingNode()?null:before,after)
                    .put("resourceId",server).put("nodeId",id).put("toolName",name)
                    .put("targetRevision",after.path("revision").asLong()).put("toolDefinitionDigest",digest(definition)));
        }
    }

    static ArrayNode comparison(ObjectNode base,ObjectNode draft){
        var changes=J.arr();
        var left=byId(base.path("graph").path("nodes"));
        var right=byId(draft.path("graph").path("nodes"));
        for(String id:keys(left,right)){
            var old=left.get(id);var current=right.get(id);
            if(current!=null)tools(changes,base,draft,id,old,current);
            var before=executable(old,base);var after=executable(current,draft);
            if(Objects.equals(before,after))continue;
            var n=current==null?old:current;
            var cfg=n.path("config");
            String type=n.path("type").asText();
            String kind=switch(type){
                case "llm","prompt" -> "prompt";
                case "api" -> "api";
                case "function" -> "python";
                case "knowledge" -> cfg.hasNonNull("libraryId")?"knowledge":"workflow";
                case "recall" -> cfg.path("libraries").isEmpty()?"workflow":"knowledge";
                default -> "workflow";
            };
            String field=switch(type){case "prompt"->"template";case "llm"->"instruction";default->"config";};
            var row=change(kind,field,n.path("name").asText(id),before,after).put("nodeId",id).put("nodeType",type);
            row.set("origin",cfg.get("origin"));
            for(String key:List.of("apiId","functionId","libraryId"))if(cfg.hasNonNull(key))row.set("resourceId",cfg.get(key));
            if("recall".equals(type))row.set("libraryIds",cfg.path("libraries").deepCopy());
            changes.add(row);
        }
        var original=byId(base.path("graph").path("edges"));
        var next=byId(draft.path("graph").path("edges"));
        for(String id:keys(original,next)){
            var old=original.get(id);var current=next.get(id);
            if(Objects.equals(old,current))continue;
            var edge=current==null?old:current;
            String kind=switch(edge.path("route").path("kind").asText()){
                case "rule"->"ruleEdge";case "intent"->"intentEdge";default->"workflow";
            };
            changes.add(change(kind,"edge",edge.path("from").asText()+" → "+edge.path("to").asText(),old,current)
                    .put("edgeId",id).put("nodeId",edge.path("from").asText()));
        }
        compareOrder(changes,base,draft,right,"from");
        compareOrder(changes,base,draft,right,"to");
        var config=base.path("config");var edited=draft.path("config");
        var fields=new TreeSet<String>();
        config.fieldNames().forEachRemaining(fields::add);edited.fieldNames().forEachRemaining(fields::add);
        for(String field:fields)if(!Objects.equals(config.get(field),edited.get(field))){
            var row=change(field.startsWith("persona")?"persona":"workflow",field,"Agent · "+field,config.get(field),edited.get(field));
            // 运行差异已经按展开后的节点和边记录。这里保留对应的配置变化，便于核查来源。
            row.put("configurationOnly",true);changes.add(row);
        }
        return changes;
    }
}

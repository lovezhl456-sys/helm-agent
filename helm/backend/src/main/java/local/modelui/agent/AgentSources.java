package local.modelui.agent;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import local.modelui.workflow.GeneralWorkflows;
import local.modelui.workflow.ToolPolicyConfig;
import local.modelui.workflow.Workflows;

/** 仅信任上次服务端生成的基线。复用整段子图，包括已有嵌套实例，不从画布自报来源生成授权。 */
final class AgentSources {
    final JsonNode base;
    private final Set<String> retained=new HashSet<>();
    private final Map<String,JsonNode> policyUpdates=new HashMap<>();

    AgentSources(JsonNode base,JsonNode config){
        this.base=base;
        config.path("flows").forEach(f->retained.add(f.path("workflowId").asText()));
        config.path("preprocessors").forEach(f->retained.add(f.asText()));
    }
    static AgentSources load(Connection c,ObjectNode agent)throws SQLException{
        if(agent==null)return new AgentSources(J.obj(),J.obj());
        var row=Db.one(c,"SELECT graph_json FROM agent_graph_bases WHERE workflow_id=?",agent.path("workflow_id").asText());
        return new AgentSources(row==null?J.obj():Checks.decoded(row,"graph_json"),Checks.decoded(agent,"config"));
    }
    void select(Connection c, JsonNode selection, JsonNode config)throws SQLException{
        if(selection.isMissingNode())return;
        if(!selection.isObject())throw ApiError.invalid("请选择要采用的来源修订。");
        for(var item:selection.properties()){
            String id=Checks.uuid(item.getKey());
            if(!retained.contains(id)||!new AgentSources(base,config).retained.contains(id))
                throw ApiError.invalid("只能更新已绑定且仍保留的来源："+id);
            var source=Workflows.current(c,id);
            if(Checks.positive(item.getValue())!=source.path("revision").asLong())
                throw Agents.conflict("来源已有更新，请重新预览："+id);
            var missing=missingPolicies(id,source);
            if(missing.isEmpty())retained.remove(id);
            else policyUpdates.putAll(missing);
        }
    }
    // 仅同一来源、同一修订、同一节点且基线无策略时提供补入。
    // 用户确认预览后只合并缺失字段，不重新展开嵌套流程，也不影响已发布的快照。
    private Map<String,JsonNode> missingPolicies(String ref,JsonNode source){
        var result=new HashMap<String,JsonNode>();
        var end=exit(ref);
        if(end==null||end.at("/config/origin/revision").asLong(-1)!=source.path("revision").asLong())return result;
        var settings=new HashMap<String,JsonNode>();
        var nodes=Checks.decoded(source,"graph_json").path("nodes");
        var names=new HashMap<String,String>();
        for(var node:base.path("nodes")){
            var origin=node.at("/config/origin");
            if(ref.equals(origin.path("workflowId").asText())&&origin.has("nodeId"))
                names.put(origin.path("nodeId").asText(),node.path("id").asText());
        }
        for(var node:nodes){
            if(!"llm".equals(node.path("type").asText()))continue;
            var cfg=node.path("config");
            if(!cfg.has("toolPolicy")&&!"strict".equals(cfg.path("toolCallMode").asText()))continue;
            var fields=J.obj();
            for(String key:List.of("toolCallMode","backupModelId","toolPolicy","backupTriggers","allowFencedExamples"))
                if(cfg.has(key))fields.set(key,cfg.get(key).deepCopy());
            ToolPolicyConfig.remap(fields.path("toolPolicy"),path->AgentTemplate.remap(path,names));
            settings.put(node.path("id").asText(),fields);
        }
        for(var node:base.path("nodes")){
            var cfg=node.path("config");
            var origin=cfg.path("origin");
            if(!"llm".equals(node.path("type").asText())||!ref.equals(origin.path("workflowId").asText())
                    ||source.path("revision").asLong()!=origin.path("revision").asLong(-1)
                    ||cfg.has("toolCallMode")||cfg.has("backupModelId")||cfg.has("toolPolicy"))continue;
            var update=settings.get(origin.path("nodeId").asText());
            if(update!=null)result.put(node.path("id").asText(),update);
        }
        return result;
    }
    private JsonNode exit(String ref){
        String id=AgentTemplate.prefix(ref)+"result";
        for(var n:base.path("nodes"))if(n.path("id").asText().equals(id))return n;
        return null;
    }
    String outputKey(Connection c,String ref)throws SQLException{
        if(!retained.contains(ref))return GeneralWorkflows.requireSource(c,ref).path("outputKey").asText();
        var node=exit(ref);
        if(node==null)throw missing(ref);
        if(!node.path("config").hasNonNull("systemKey"))
            throw GeneralWorkflows.invalid("业务场景不可用作通用前置工作流："+ref);
        if(Db.one(c,"SELECT 1 FROM workflows WHERE id=? AND deleted_ms IS NULL",ref)==null)
            throw Agents.conflict("前置流程已失效，请替换或解除绑定："+ref);
        return node.path("config").path("systemKey").asText();
    }
    private static ApiError missing(String ref){
        return Agents.conflict("原来源快照不完整，请核对后显式采用新版或解除绑定："+ref);
    }
    ArrayNode list(Connection c)throws SQLException{
        ArrayNode result=J.arr();
        for(String ref:new TreeSet<>(retained)){
            var node=exit(ref);
            var row=Db.one(c,"SELECT name,revision,graph_json FROM workflows WHERE id=? AND deleted_ms IS NULL",ref);
            var item=J.obj("id",ref,"revision",node==null?null:node.path("config").path("origin").get("revision"),
                    "name",node==null?ref:node.path("name").asText().replaceFirst(" · 返回$",""),
                    "latestRevision",row==null?null:row.get("revision"),"latestName",row==null?null:row.get("name"),
                    "general",node!=null&&node.path("config").has("systemKey"));
            if(row!=null&&!missingPolicies(ref,row).isEmpty())item.put("policyUpdateAvailable",true);
            result.add(item);
        }
        return result;
    }
    String[] restore(ObjectNode dest,String ref,String ns,double x,double y,String input){
        if(!retained.contains(ref))return null;
        String original=AgentTemplate.prefix(ref);
        for(var n:base.path("nodes"))if(n.path("id").asText().equals(ns+"result"))original=ns;
        ObjectNode group=J.obj("nodes",J.arr(),"edges",J.arr());
        ArrayNode nodes=(ArrayNode)group.get("nodes"),edges=(ArrayNode)group.get("edges");
        Map<String,String> ids=new HashMap<>();
        double left=Double.POSITIVE_INFINITY,top=Double.POSITIVE_INFINITY;
        String start=null;
        for(var n:base.path("nodes")){
            String id=n.path("id").asText();
            if(!id.startsWith(original))continue;
            String mapped=ns+id.substring(original.length());
            ids.put(id,mapped);
            ObjectNode copy=n.deepCopy();
            copy.put("id",mapped);
            if(policyUpdates.get(id) instanceof ObjectNode updates)
                ((ObjectNode)copy.get("config")).setAll(updates.deepCopy());
            nodes.add(copy);
            left=Math.min(left,n.path("x").asDouble());top=Math.min(top,n.path("y").asDouble());
            if("flowInput".equals(n.path("type").asText())&&ref.equals(n.path("config").path("origin").path("workflowId").asText())){
                start=mapped;
                ((ObjectNode)copy.get("config")).put("inputTemplate",input);
            }
        }
        if(start==null||!ids.containsKey(original+"result"))throw missing(ref);
        for(var n:nodes)translate((ObjectNode)n,x-left,y-top);
        for(var e:base.path("edges")){
            String a=ids.get(e.path("from").asText()),b=ids.get(e.path("to").asText());
            if(a==null||b==null)continue;
            ObjectNode copy=e.deepCopy();
            copy.put("id",ns+e.path("id").asText().substring(original.length())).put("from",a).put("to",b);
            for(var p:copy.path("points"))translate((ObjectNode)p,x-left,y-top);
            edges.add(copy);
        }
        if(!original.equals(ns))AgentTemplate.renameReferences(group,ids);
        ((ArrayNode)dest.get("nodes")).addAll(nodes);
        ((ArrayNode)dest.get("edges")).addAll(edges);
        return new String[]{start,ns+"result"};
    }
    private static void translate(ObjectNode o,double x,double y){
        o.put("x",o.path("x").asDouble()+x).put("y",o.path("y").asDouble()+y);
    }
    static ObjectNode preview(ObjectNode old, ObjectNode previous, JsonNode cfg, ObjectNode graph,
                              long templateRevision, JsonNode selection, boolean replace){
        var result=J.obj("workflowRevision",previous.get("revision"),"templateRevision",templateRevision,
            "nodes",graph.path("nodes").size(),"edges",graph.path("edges").size(),"replace",replace,
            "previewKey",J.hash(J.arr(old.get("id"),old.get("revision"),previous.get("revision"),cfg,graph,templateRevision,selection,replace)));
        var changes=result.putArray("changes");
        var before=Checks.decoded(previous,"graph_json");
        for(String section:List.of("nodes","edges")){
            var prior=new LinkedHashMap<String,JsonNode>();
            before.path(section).forEach(n->prior.put(n.path("id").asText(),n));
            String kind=section.equals("nodes")?"节点":"连线";
            for(var n:graph.path(section)){
                String id=n.path("id").asText();
                var original=prior.remove(id);
                if(original==null||!J.hash(original).equals(J.hash(n)))
                    changes.add((original==null?"新增":"更新")+kind+" · "+n.path("name").asText(id));
            }
            for(var n:prior.values())changes.add("移除"+kind+" · "+n.path("name").asText(n.path("id").asText()));
        }
        return result;
    }
}

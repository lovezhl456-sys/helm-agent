package local.modelui.workflow;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.HashMap;
import java.util.List;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.integration.http.definition.HttpVersions;

/** 核对意图子流程可以从本轮输入确定的路径参数。规则边、普通工作流与有分支的路径不做推测。 */
final class IntentInputs {
    private IntentInputs() {}

    static ObjectNode missingPath(Connection c,JsonNode graph,List<JsonNode> routes,JsonNode intent,JsonNode context)throws SQLException{
        var nodes=new HashMap<String,JsonNode>();
        for(var node:graph.path("nodes"))nodes.put(node.path("id").asText(),node);
        JsonNode join=nodes.get(intent.path("from").asText());
        JsonNode entry=nodes.get(intent.path("to").asText());
        if(join==null||entry==null||!"converge".equals(join.path("type").asText())||
           !"flowInput".equals(entry.path("type").asText()))return null;
        boolean hasAnswer=false;
        for(var edge:routes)if("default".equals(edge.path("route").path("kind").asText())){
            var target=nodes.get(edge.path("to").asText());
            if(target!=null&&"answer".equals(target.path("config").path("agentRole").asText()))hasAnswer=true;
        }
        if(!hasAnswer)return null;
        // 仅检查无副作用且来源完整的入口和文本处理。遇到选择、汇合、跨步字段或其他节点立即交还正常执行。
        JsonNode current=entry,scope=context;
        var prior=J.obj();
        for(int left=nodes.size();left>0;left--){
            String type=current.path("type").asText();
            if("api".equals(type))return emptyBinding(c,current,scope,prior);
            if(!"flowInput".equals(type)&&!"text".equals(type))return null;
            String field="flowInput".equals(type)?"inputTemplate":"source";
            if(GraphOps.field(current,field).contains("nodes."))return null;
            JsonNode next=null;
            for(var edge:graph.path("edges"))if(current.path("id").equals(edge.path("from"))){
                if(next!=null||edge.has("route")||edge.hasNonNull("breakpoint"))return null;
                next=nodes.get(edge.path("to").asText());
            }
            if(next==null)return null;
            for(var edge:graph.path("edges"))if(next.path("id").equals(edge.path("to"))&&
                !current.path("id").equals(edge.path("from")))return null;
            try{scope=GraphOps.deterministic(current,scope,List.of(scope)).output();}
            catch(ApiError invalid){return null;}
            prior.set(current.path("id").asText(),scope);
            current=next;
        }
        return null;
    }
    private static ObjectNode emptyBinding(Connection c,JsonNode node,JsonNode input,ObjectNode prior)throws SQLException{
        var cfg=node.path("config");
        var fields=cfg.path("bindings").fields();
        while(fields.hasNext()){
            var binding=fields.next();
            JsonNode value=binding.getValue();
            if(!"variable".equals(value.path("source").asText()))continue;
            String path=value.path("path").asText();
            JsonNode actual=path.startsWith("nodes.")?GraphOps.read(prior,path.substring(6)):GraphOps.read(input,path);
            if(actual==null||!actual.isTextual()||!actual.asText().isBlank())continue;
            if(!cfg.hasNonNull("apiRevision"))return null;
            JsonNode definition=cfg.hasNonNull("qualityApiDefinition")?cfg.get("qualityApiDefinition"):
                HttpVersions.version(c,cfg.path("apiId").asText(),cfg.path("apiRevision").asLong()).def();
            for(var f:definition.path("inputs"))if("path".equals(f.path("in").asText())&&binding.getKey().equals(f.path("name").asText())){
                return J.obj("code","MISSING_PATH_INPUT","field",binding.getKey(),"nodeId",node.get("id"),
                    "message","本轮缺少有效值或有多个不同编号，请向用户确认唯一的正确值，不能用历史信息代填。");
            }
        }
        return null;
    }
}

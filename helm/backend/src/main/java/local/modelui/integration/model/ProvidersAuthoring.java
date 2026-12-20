package local.modelui.integration.model;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.workflow.GraphOps;

final class ProvidersAuthoring {
    private final Providers providers;
    ProvidersAuthoring(Providers providers){this.providers=providers;}

    ObjectNode generate(JsonNode raw) {
        String prompt=raw.path("prompt").isTextual()?GraphOps.trim(raw.path("prompt").textValue()):"";
        if(prompt.isEmpty() || prompt.getBytes(StandardCharsets.UTF_8).length>16000)throw ApiError.invalid("请填写流程需求，最多 16 KiB。");
        ProvidersConfig.Model cfg=ProvidersConfig.load(providers.db.dir).generator(raw.path("modelId").textValue());
        JsonNode allowed=raw.has("mcpTools")?raw.get("mcpTools"):J.arr();
        if(!GraphOps.validRefs(allowed))throw ApiError.invalid("生成时允许的工具引用无效。");
        Set<String> refs=new LinkedHashSet<>();allowed.forEach(r->refs.add(r.textValue()));
        ArrayNode hints=J.arr();
        for(McpRegistry.Server s:providers.mcp.all()){
            for(JsonNode t:s.tools){
                String ref=s.id+"/"+t.path("name").textValue();
                if(refs.contains(ref))hints.add(J.obj("ref",ref,"name",t.path("name"),"description",t.path("description")));
            }
        }
        if(hints.size()!=refs.size())throw ApiError.invalid("所选工具已变化，请重新打开生成窗口。");
        String instruction="你是工作流画布设计器。根据用户需求只返回 JSON 对象，包含 version:1、name、nodes、edges。节点格式 {id,type,name,config}，编号仅英文数字下划线短横线。连线格式 {id,from,port,to}。一个 start，至少一个 end；有向无环，共同起点，所有路径抵达 end。branch 的 yes 和 no 均连接，其余节点出口 next。节点字段可省略使用默认值。使用 {{question}}、{{text}} 引用输入和上游输出。需要调用模型用 llm，config.mcpTools 是字符串数组，每一项直接复制可用工具的 ref 或唯一 name。节点目录 "
            +J.json(GraphOps.catalog().path("types"))+"。可用工具 "+J.json(hints)+"。";
        instruction+=" 新编排优先在 next 出口的连线上配置 route 做分支。同一来源和端口先匹配 rule（field、op、value、整数 priority），再匹配 intent（field、intent、整数 priority），同类小数优先，最后一条 kind=default。规则可用 eq、ne、contains、exists、gt、gte、lt、lte。各 route 均含 kind，同组全是路由或全是普通连线。";
        var reply=providers.model.call(cfg,ProvidersModel.body(cfg,instruction,prompt,4096,true),"plain",ProvidersHttp.ALWAYS);
        if(reply.error()!=null)throw reply.error();
        String text=GraphOps.trim(reply.text());
        if(text.endsWith("\u0060\u0060\u0060") && text.startsWith("\u0060\u0060\u0060")){
            int start=text.startsWith("\u0060\u0060\u0060json")?7:3;
            if(text.length()>=start+3)text=GraphOps.trim(text.substring(start,text.length()-3));
        }
        JsonNode graph;
        try{graph=J.readTree(text);}catch(IOException malformed){throw new ApiError(422,"GRAPH_GENERATION_INVALID","模型没有返回有效的画布 JSON，请修改描述后重新生成。");}
        if(graph==null || graph.isMissingNode())throw new ApiError(422,"GRAPH_GENERATION_INVALID","模型没有返回有效的画布 JSON，请修改描述后重新生成。");
        return J.obj("graph",layout(graph,refs),"modelId",cfg.provider+"/"+cfg.name,"usage",reply.receipt().get("usage"));
    }

    private static String resolve(JsonNode reference,Set<String> allowed) {
        if(!reference.isTextual())throw ApiError.invalid("工具引用须为字符串。");
        String name=reference.textValue();
        if(allowed.contains(name))return name;
        List<String> matching=allowed.stream().filter(r->r.substring(r.indexOf('/')+1).equals(name)).toList();
        if(matching.size()>1)throw ApiError.invalid("所选服务中有同名工具，请使用完整工具编号。");
        if(matching.isEmpty())throw ApiError.invalid("生成结果引用了未授权的工具。");
        return matching.get(0);
    }

    private static ObjectNode layout(JsonNode draft,Set<String> allowed) {
        if(!draft.path("nodes").isArray())throw ApiError.invalid("生成内容缺少节点。");
        for(JsonNode n:draft.path("nodes")){
            if(!(n instanceof ObjectNode node))throw ApiError.invalid("生成的节点格式无效。");
            node.put("x",0);node.put("y",0);
            if(n.path("config").path("mcpTools") instanceof ArrayNode selected){
                for(int i=0;i<selected.size();i++)selected.set(i,J.tree(resolve(selected.get(i),allowed)));
            }
        }
        ObjectNode graph=GraphOps.parse(draft);
        Map<String,Integer> depths=new HashMap<>();Map<Integer,Integer> lanes=new HashMap<>();
        for(JsonNode n:GraphOps.order(graph)){
            String id=n.path("id").asText(),type=n.path("type").asText();int parent=-1;Set<String> outgoing=new HashSet<>();
            for(JsonNode edge:graph.path("edges")){
                if(edge.path("to").asText().equals(id))parent=Math.max(parent,depths.getOrDefault(edge.path("from").asText(),-1));
                if(edge.path("from").asText().equals(id))outgoing.add(edge.path("port").asText());
            }
            if(!type.equals("start") && parent<0)throw ApiError.invalid("生成了与开始节点断开的分支。");
            if(!type.equals("end") && (outgoing.isEmpty() || type.equals("branch")&&!outgoing.containsAll(List.of("yes","no"))))
                throw ApiError.invalid("生成的执行路径缺少下游节点。");
            int level=parent+1;int lane=lanes.getOrDefault(level,0);
            ((ObjectNode)n).put("x",level*255).put("y",lane*160);
            lanes.put(level,lane+1);depths.put(id,level);
        }
        return graph;
    }
}

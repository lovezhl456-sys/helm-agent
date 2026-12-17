package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.List;
import java.util.function.BooleanSupplier;

public final class Providers {
    final Db db;
    final ProvidersHttp http=new ProvidersHttp();
    final ProvidersModel model=new ProvidersModel(http);
    final McpRegistry mcp;

    public Providers(Db db){this.db=db;this.mcp=new McpRegistry(db);}

    public ObjectNode health(){
        try{return ProvidersConfig.load(db.dir).publicInfo();}
        catch(ApiError rejected){
            return J.obj("models",J.arr(),"defaultModel","","modelLabel",null,"modelConfigured",false,"modelConfigError",rejected.getMessage());
        }
    }

    public JsonNode profile(JsonNode graph){
        boolean hasLlm=false,hasTools=false;
        for(JsonNode n:graph.path("nodes")){
            hasLlm |= n.path("type").asText().equals("llm");
            hasTools |= n.path("config").path("mcpTools").isArray() && !n.path("config").path("mcpTools").isEmpty();
        }
        ObjectNode binding=null;
        if(hasLlm)try{binding=ProvidersConfig.load(db.dir).profile(graph);}catch(ApiError unconfigured){/* 提交仍可创建，实际执行时报告配置错误。 */}
        if(hasTools){
            if(binding==null)binding=J.obj();ObjectNode revisions=J.obj();
            for(McpRegistry.Server s:mcp.all())revisions.put(s.id,s.revision);
            binding.set("mcpRevisions",revisions);
        }
        return binding==null?J.M.nullNode():binding;
    }

    public record Prepared(String provider,String model,ObjectNode body,ObjectNode rendered,
                           ProvidersConfig.Model binding,List<McpRegistry.Tool> tools){}
    public record Outcome(String text,ObjectNode receipt,ApiError error){}

    public Prepared prepare(ObjectNode node,ObjectNode context,JsonNode profile){
        ProvidersConfig.Model cfg=ProvidersConfig.load(db.dir).resolve(node,profile);
        ProvidersModel.Request req=ProvidersModel.prepare(node,context,cfg);
        List<McpRegistry.Tool> tools=mcp.selected(node,profile);
        if(!tools.isEmpty()){
            ArrayNode definitions=J.arr();
            tools.forEach(t->definitions.add(t.function(cfg.provider)));
            req.body().set("tools",definitions);
            GraphOps.recordLimit(req.body());
        }
        ObjectNode body=cfg.fast()&&!tools.isEmpty()?OpenAiResponses.body(req.body()):req.body();
        if(!tools.isEmpty() && cfg.streamTools){
            body.put("stream",true);
            if(!body.has("input"))body.set("stream_options",J.obj("include_usage",true));
            GraphOps.recordLimit(body);
        }
        return new Prepared(cfg.provider,cfg.name,body,req.rendered(),cfg,tools);
    }

    public Outcome invoke(Prepared prepared,String runId,ObjectNode node,BooleanSupplier cancelled) {
        return new McpExecution(http,model,mcp).run(prepared,runId,node,cancelled);
    }

    public ObjectNode servers(){return mcp.publicList();}
    public ObjectNode create(JsonNode raw){return mcp.save(null,raw);}
    public ObjectNode update(String id,JsonNode raw){return mcp.save(id,raw);}
    public ObjectNode remove(String id,JsonNode raw){return mcp.remove(id,raw);}
    public ObjectNode discover(JsonNode raw){
        String id=raw.path("id").textValue();
        var s=McpRegistry.edited(raw,id==null?null:mcp.get(id));
        try(McpSession session=McpSession.open(s,http,ProvidersHttp.ALWAYS)){return J.obj("tools",session.tools());}
    }
    public ObjectNode generate(JsonNode raw){
        return new ProvidersAuthoring(this).generate(raw);
    }
}

package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.List;
import java.util.function.BooleanSupplier;
import java.util.function.Supplier;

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
        boolean hasLlm=false,hasTools=false,requiresTool=false;
        for(JsonNode n:graph.path("nodes")){
            hasLlm |= n.path("type").asText().equals("llm");
            hasTools |= n.path("config").path("mcpTools").isArray() && !n.path("config").path("mcpTools").isEmpty();
            requiresTool |= n.path("config").has("toolPolicy");
        }
        ObjectNode binding=null;
        if(hasLlm)try{binding=ProvidersConfig.load(db.dir).profile(graph);}catch(ApiError unconfigured){
            // 模型配置损坏时仍固定执行要求和空指纹，防止后续被节点结束语掩盖。
            if(requiresTool)binding=new ProvidersConfig().profile(graph);
        }
        if(hasTools){
            if(binding==null)binding=J.obj();ObjectNode revisions=J.obj();
            for(McpRegistry.Server s:mcp.all())revisions.put(s.id,s.revision);
            binding.set("mcpRevisions",revisions);
        }
        return binding==null?J.M.nullNode():binding;
    }

    public record Prepared(String provider,String model,ObjectNode body,ObjectNode rendered,
                           ProvidersConfig.Model binding,List<McpRegistry.Tool> tools,boolean strict,
                           JsonNode toolPolicy, Supplier<Prepared> backup) {
        String id() { return provider + "/" + model; }
        boolean canSwitch(int round, boolean noToolsSent, ApiError error) {
            return strict && round == 1 && noToolsSent && backup != null
                    && error != null && "MODEL_TOOL_BLOCKED".equals(error.code);
        }
        boolean canReview(int round) {
            return round == 1 && !strict && binding.verifyTextTools;
        }
    }
    public record Outcome(String text,ObjectNode receipt,ApiError error,Prepared actual){}

    public Prepared prepare(ObjectNode node,ObjectNode context,JsonNode profile){
        ProvidersConfig.Model cfg=ProvidersConfig.load(db.dir).resolve(node,profile);
        List<McpRegistry.Tool> tools=mcp.selected(node,profile);
        var frozen = profile.path("nodes").path(node.path("id").asText());
        boolean strict = "strict".equals(frozen.path("toolCallMode").asText());
        JsonNode toolPolicy = frozen.path("toolPolicy");
        Supplier<Prepared> backup = null;
        if (strict && frozen.has("backup")) {
            backup = () -> {
                // 切换时重新核对快照，从原输入构造新协议的请求，不继承主模型的草稿和专属选项。
                var alternate = ProvidersConfig.load(db.dir).resolveBackup(node,profile);
                var copy = node.deepCopy();
                var options = (ObjectNode) copy.path("config");
                options.put("modelId", frozen.path("backup").path("id").asText());
                options.remove(List.of("reasoningEffort", "fastMode"));
                return prepareForModel(copy, context, alternate, tools, true, toolPolicy, null);
            };
        }
        return prepareForModel(node, context, cfg, tools, strict, toolPolicy, backup);
    }

    private Prepared prepareForModel(ObjectNode node, ObjectNode context, ProvidersConfig.Model cfg,
                                     List<McpRegistry.Tool> tools, boolean strict, JsonNode toolPolicy, Supplier<Prepared> backup) {
        ProvidersModel.Request req=ProvidersModel.prepare(node,context,cfg);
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
        return new Prepared(cfg.provider,cfg.name,body,req.rendered(),cfg,tools,strict,toolPolicy,backup);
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

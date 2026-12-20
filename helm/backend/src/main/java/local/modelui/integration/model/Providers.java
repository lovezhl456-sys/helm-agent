package local.modelui.integration.model;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.List;
import java.util.function.BooleanSupplier;
import java.util.function.Supplier;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import local.modelui.workflow.GraphOps;

public final class Providers {
    final Db db;
    final ProvidersHttp http=new ProvidersHttp();
    final ProvidersModel model=new ProvidersModel(http);
    final McpRegistry mcp;


    public ProvidersHttp http() { return http; }
    public McpRegistry mcp() { return mcp; }
    public ProvidersModel model() { return model; }

    public Providers(Db db){this.db=db;this.mcp=new McpRegistry(db);}

    public ProvidersConfig config() {
        return ProvidersConfig.load(db.dir);
    }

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
            requiresTool |= n.path("config").has("toolPolicy") || "strict".equals(n.at("/config/toolCallMode").asText());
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
        return binding==null?com.fasterxml.jackson.databind.node.NullNode.getInstance():binding;
    }

    public record Prepared(String provider,String model,ObjectNode body,ObjectNode rendered,
                           ProvidersConfig.Model binding,McpInputs inputs,JsonNode frozen,Supplier<Prepared> backup) {
        public String id() { return provider + "/" + model; }
        public boolean strict() { return "strict".equals(frozen.path("toolCallMode").asText()); }
        public boolean examples() { return frozen.path("allowFencedExamples").asBoolean() && tools().isEmpty(); }
        public List<McpRegistry.Tool> tools() { return inputs.tools; }
        public JsonNode toolPolicy() { return frozen.path("toolPolicy"); }
        boolean hasTrigger(String trigger) {
            for (var option:frozen.path("backupTriggers"))
                if (trigger.equals(option.textValue())) return true;
            return false;
        }
        public String switchTrigger(int round,boolean noToolsSent,ApiError error) {
            if (!strict() || round!=1 || !noToolsSent || backup==null || error==null) return null;
            if ("MODEL_TOOL_BLOCKED".equals(error.code)) return "blockedText";
            String trigger=switch (error.code) {
                case "MCP_CALL_REQUIRED" -> "missingCall";
                case "MCP_ARGUMENTS" -> "invalidArguments";
                case "MODEL_RATE_LIMITED" -> "unavailable";
                case "MODEL_OUTCOME_UNKNOWN" -> error.data().path("transportFailure").asBoolean()
                        || error.data().path("upstreamStatus").asInt()>=500 ? "unavailable" : null;
                default -> null;
            };
            return trigger!=null && hasTrigger(trigger) ? trigger : null;
        }
        public boolean canReview(int round) {
            return round == 1 && !strict() && binding.verifyTextTools;
        }
    }
    public record Outcome(String text,ObjectNode receipt,ApiError error,Prepared actual,String primaryError){}

    public List<McpRegistry.Tool> selectedTools(JsonNode node,JsonNode profile) {
        var tools=mcp.selected(node,profile);
        var policy=profile.path("nodes").path(node.path("id").asText()).path("toolPolicy");
        McpOperations.validate(policy,tools);
        return tools;
    }

    public Prepared prepare(ObjectNode node,ObjectNode context,JsonNode profile){
        ProvidersConfig.Model cfg=ProvidersConfig.load(db.dir).resolve(node,profile);
        var frozen = profile.path("nodes").path(node.path("id").asText());
        boolean strict = "strict".equals(frozen.path("toolCallMode").asText());
        var inputs=new McpInputs(frozen.path("toolPolicy"),context,selectedTools(node,profile));
        Supplier<Prepared> backup = null;
        if (strict && frozen.has("backup")) {
            backup = () -> {
                // 切换时重新核对快照，从原输入构造新协议的请求，不继承主模型的草稿和专属选项。
                var alternate = ProvidersConfig.load(db.dir).resolveBackup(node,profile);
                var copy = node.deepCopy();
                var options = (ObjectNode) copy.path("config");
                options.put("modelId", frozen.path("backup").path("id").asText());
                options.remove(List.of("reasoningEffort", "fastMode"));
                return prepareForModel(copy, context, alternate, inputs, frozen, null);
            };
        }
        return prepareForModel(node, context, cfg, inputs, frozen, backup);
    }

    private Prepared prepareForModel(ObjectNode node, ObjectNode context, ProvidersConfig.Model cfg,
                                     McpInputs inputs, JsonNode frozen, Supplier<Prepared> backup) {
        var tools=inputs.tools;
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
        return new Prepared(cfg.provider,cfg.name,body,req.rendered(),cfg,inputs,frozen,backup);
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

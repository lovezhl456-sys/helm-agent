package local.modelui.quality.replay;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.ArrayList;
import java.util.List;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.integration.function.FunctionsRuntime;
import local.modelui.integration.http.HttpAssetsCall;
import local.modelui.integration.http.HttpAssetsDefinition;
import local.modelui.knowledge.KnowledgeOutput;
import local.modelui.knowledge.definition.RecallOptions;
import local.modelui.quality.release.QualityKnowledgeImpact;
import local.modelui.quality.repair.QualityChangeSet;
import local.modelui.workflow.GraphOps;
import local.modelui.workflow.NodeFields;

final class QualityReplayAssets {
    private final QualityReplayMatcher ctx;
    private final QualityReplayIsolation isolation;
    QualityReplayAssets(QualityReplayMatcher ctx) {
        this.ctx=ctx;isolation=new QualityReplayIsolation(ctx);
    }
    GraphOps.Step function(ObjectNode node,ObjectNode context){
        JsonNode cfg=node.path("config");
        String target=cfg.path("functionId").asText();
        int version=cfg.path("functionVersion").asInt();
        var values=NodeFields.bind(cfg.path("bindings"),context);
        var result=ctx.call(node.path("id").asText(),"function",target,1,values,()->{
            JsonNode def=cfg.hasNonNull("qualityFunctionDefinition")?cfg.get("qualityFunctionDefinition")
                :ctx.q.functions().version(target,version).path("definition");
            return ctx.q.functions().evaluate(def,values);
        });
        var out=context.deepCopy();
        out.set("result",result);out.put("text",J.json(result));
        out.set("functionCall",J.obj("id",target,"version",version,"input",values,"environment",FunctionsRuntime.environment()));
        return new GraphOps.Step(out,"next","函数回放完成");
    }

    GraphOps.Step api(ObjectNode node,ObjectNode context){
        JsonNode cfg=node.path("config");
        String api=cfg.path("apiId").asText();long rev=cfg.path("apiRevision").asLong();
        ObjectNode definition=cfg.hasNonNull("qualityApiDefinition")?(ObjectNode)cfg.get("qualityApiDefinition"):
            ctx.q.db().read(c->QualityChangeSet.api(c,api,rev));
        var values=NodeFields.bind(cfg.path("bindings"),context);
        JsonNode raw=ctx.call(node.path("id").asText(),"api",api,1,values,()->isolation.api(definition,values));
        if(raw.has("ok")&&!raw.path("ok").asBoolean()&&!raw.has("response"))throw new ApiError(422,"API_FAILED","接口没有可用的回放响应。");
        if(raw.path("status").asInt(200)<200||raw.path("status").asInt(200)>=300)
            throw new ApiError(422,"API_HTTP_STATUS","回放接口返回失败状态。");
        var mapped=J.obj();JsonNode response=raw.has("response")?raw.get("response"):raw;
        for(var f:definition.path("outputs")){
            String path=f.path("path").asText();
            JsonNode value=HttpAssetsCall.select(response,path);
            if(value==null||value.isNull()||value.isMissingNode()){
                if(!f.path("required").asBoolean(true))continue;
                throw new ApiError(422,"API_OUTPUT_MISSING","响应缺少 "+path+"。");
            }
            if(!HttpAssetsDefinition.matches(value,f.path("type").asText()))
                throw new ApiError(422,"API_OUTPUT_TYPE","输出类型与响应不一致。");
            mapped.set(f.path("name").asText(),value);
        }
        var out=context.deepCopy();
        ObjectNode call=raw.isObject()?raw.deepCopy():J.obj("response",raw);
        call.set("mapped",mapped);
        HttpAssetsDefinition.applyResult(out,mapped,call,definition.path("outputScope").asText());
        return new GraphOps.Step(out,"next","已按本侧的接口定义映射回执");
    }

    GraphOps.Step knowledge(ObjectNode node,ObjectNode context){
        JsonNode cfg=node.path("config");
        boolean many=node.path("type").asText().equals("recall");
        int k=cfg.has("topK")?RecallOptions.top(cfg.path("topK")):3;
        String query=GraphOps.expand(GraphOps.field(node,"query"),context);
        var tags=RecallOptions.tags(cfg.path("contentTags"));
        JsonNode libraries=many?cfg.path("libraries"):J.arr(cfg.get("libraryId"));
        List<JsonNode> searches=new ArrayList<>();
        for(JsonNode lib:libraries){
            var args=J.obj("libraryId",lib,"query",query,"topK",k,"contentTags",tags);
            JsonNode data=ctx.call(node.path("id").asText(),"knowledge",lib.asText(),1,args,()->{
                JsonNode change=ctx.batch.path("knowledgePreview");
                if("candidate".equals(ctx.side.path("side").asText())&&change.path("libraryId").equals(lib)){
                    var snap=ctx.q.db().read(c->QualityKnowledgeImpact.preview(c,change));
                    return ctx.q.knowledge().preview(lib.asText(),query,k,tags,snap);
                }
                return ctx.q.knowledge().search(lib.asText(),query,k,tags);
            });
            searches.add(data);
        }
        var result=KnowledgeOutput.assemble(context.deepCopy(),searches,k,tags,many);
        return new GraphOps.Step(result,"next","隔离检索"+KnowledgeOutput.note(result,many));
    }
}

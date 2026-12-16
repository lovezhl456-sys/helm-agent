package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.nio.charset.StandardCharsets;
import java.util.*;

/** 模型的每一轮和本轮中的各个工具独立比对。 */
final class QualityReplayModel {
    private final QualityReplayMatcher ctx;
    private final QualityReplayIsolation isolation;
    QualityReplayModel(QualityReplayMatcher ctx) {
        this.ctx=ctx;this.isolation=new QualityReplayIsolation(ctx);
    }

    GraphOps.Step execute(ObjectNode node,ObjectNode context,JsonNode profile){
        String id=node.path("id").asText(),format=GraphOps.field(node,"format");
        var prepared=ctx.q.providers.prepare(node,context,profile);
        ObjectNode body=prepared.body().deepCopy();
        Set<String> seen=new HashSet<>();
        for(int round=1;round<=5;round++){
            var offered=J.arr();
            for(var tool:prepared.tools())offered.add(QualityToolEvidence.binding(tool));
            var data=ctx.call(id,"llm",prepared.model(),round,body.deepCopy(),offered.isEmpty()?null:J.obj("offered",offered),()->{
                var response=ctx.q.providers.model.call(prepared.binding(),body,format,ctx::cancelled);
                if(response.error()!=null)throw response.error();
                return J.obj("text",response.text(),"message",response.toolMessage(),"receipt",response.receipt());
            });
            var message=data.path("message");
            if(!message.path("tool_calls").isArray()||message.path("tool_calls").isEmpty()){
                String text=data.path("text").asText("");
                if(text.isBlank())throw new ApiError(422,"MODEL_RESPONSE_INVALID","模型回放未返回文本。");
                ObjectNode out=context.deepCopy();out.set("modelRequest",prepared.rendered());out.put("text",text);
                if("structured".equals(format)){
                    out.set("structured",EngineModel.structured(node.path("config").path("outputSchema"),text));
                }
                if(node.path("config").has("agentRole"))out.remove("conversation");
                return new GraphOps.Step(out,"next","模型回放完成");
            }
            var calls=message.path("tool_calls");
            var modelCall=ctx.decisions.get(ctx.decisions.size()-1);
            if(round==5||seen.size()+calls.size()>8)throw new ApiError(422,"MCP_LIMIT","工具调用超过限制。");
            // 复用真实执行的续轮逻辑，确保历史 output 项及工具返回顺序与原请求完全相同。
            ProvidersModel.appendAssistant(body,message,prepared.provider());
            record Intent(String callId,McpRegistry.Tool tool,JsonNode args){}
            List<Intent> verified=new ArrayList<>();
            for(var call:calls) {
                String key=call.path("id").asText();
                if(!call.path("id").isTextual()||key.isBlank()||key.getBytes(StandardCharsets.UTF_8).length>256
                    ||!seen.add(key)||!"function".equals(call.path("type").asText()))throw ApiError.invalid("工具请求编号无效。");
                String alias=call.path("function").path("name").asText();
                var tool=prepared.tools().stream().filter(t->t.alias().equals(alias)).findFirst().orElseThrow(()->ApiError.invalid("工具未绑定。"));
                var args=J.parse(call.path("function").path("arguments").asText());
                if(!args.isObject())throw ApiError.invalid("工具入参应为对象。");
                GraphOps.recordLimit(args);
                verified.add(new Intent(key,tool,args));
            }
            for(var request:verified){
                var tool=request.tool();
                String target=tool.server().id+"/"+tool.definition().path("name").asText();
                var evidence=QualityToolEvidence.binding(tool).put("requestId",request.callId());
                evidence.set("modelCallId",modelCall.get("callId"));
                var result=ctx.call(id,"mcp",target,round,request.args(),evidence,()->{
                    NodeFields.validate(tool.definition().path("inputSchema"),request.args(),"$");
                    return isolation.mcp(tool,request.args(),evidence);
                });
                ProvidersModel.appendTool(body,request.callId(),result);
            }
            GraphOps.recordLimit(body);
        }
        throw new ApiError(422,"MCP_LIMIT","工具调用超过限制。");
    }
}

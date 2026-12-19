package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.*;

/** 模型的每一轮和本轮中的各个工具独立比对。 */
final class QualityReplayModel {
    private final QualityReplayMatcher ctx;
    private final QualityReplayIsolation isolation;
    QualityReplayModel(QualityReplayMatcher ctx) {
        this.ctx=ctx;this.isolation=new QualityReplayIsolation(ctx);
    }

    private JsonNode modelTurn(String id, String format, Providers.Prepared prepared, ObjectNode body,
                               int round, McpToolPolicy policy, ModelToolAdapter.Review review) {
        var offered=J.arr();
        for(var tool:prepared.tools())offered.add(QualityToolEvidence.binding(tool));
        return ctx.call(id,"llm",prepared.model(),round,body.deepCopy(),
                offered.isEmpty()?null:J.obj("offered",offered),()->{
            var response=ctx.q.providers.model.call(prepared.binding(),body,format,ctx::cancelled,
                    prepared.strict(),prepared.toolPolicy().isObject());
            if(response.error()!=null) {
                policy.checkReply(response);
                if(review!=null)review.check(response);
                throw response.error();
            }
            return J.obj("text",response.text(),"message",response.toolMessage(),"receipt",response.receipt());
        },data->{
            var reply=new ProvidersModel.Reply(ProvidersModel.emptyReceipt(),data.path("text").asText(""),
                    data.hasNonNull("message")?data.get("message"):null,null);
            policy.checkReply(reply);
            if(review!=null)review.check(reply);
        });
    }

    GraphOps.Step execute(ObjectNode node,ObjectNode context,JsonNode profile){
        String id=node.path("id").asText(),format=GraphOps.field(node,"format");
        var prepared=ctx.q.providers.prepare(node,context,profile);
        ObjectNode body=prepared.body().deepCopy();
        Set<String> seen=new HashSet<>();
        var policy=new McpToolPolicy(prepared.toolPolicy());
        boolean enhanced=prepared.toolPolicy().isObject();
        ModelToolAdapter.Review review=null;
        for(int round=1;round<=5;round++){
            JsonNode data;
            try {
                data=modelTurn(id,format,prepared,body,round,policy,review);
                review=null;
            } catch(ApiError error) {
                ctx.check();
                if(prepared.canSwitch(round,seen.isEmpty(),error)){
                    prepared=prepared.backup().get();
                    body=prepared.body().deepCopy();
                    continue;
                }
                if(prepared.canReview(round) && error instanceof ModelToolAdapter.Review candidate){
                    candidate.prepare(body,prepared.tools(),policy);
                    review=candidate;
                    continue;
                }
                throw error;
            }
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
            // 即使模型响应来自历史，也先按本侧授权和参数定义核对整批；实际调用仍只走回放隔离器。
            var verified=McpExecution.calls(calls,prepared.tools(),seen,policy::replayArguments);
            ProvidersModel.appendAssistant(body,message,prepared.provider());
            for(var request:verified){
                var tool=request.tool();
                String target=tool.server().id+"/"+tool.definition().path("name").asText();
                var evidence=QualityToolEvidence.binding(tool).put("requestId",request.id());
                evidence.set("modelCallId",modelCall.get("callId"));
                var result=ctx.call(id,"mcp",target,round,request.args(),evidence,()->{
                    if(!enhanced)NodeFields.validate(tool.definition().path("inputSchema"),request.args(),"$");
                    return isolation.mcp(tool,request.args(),evidence,policy);
                });
                policy.succeeded(result);
                ProvidersModel.appendTool(body,request.id(),result);
            }
            GraphOps.recordLimit(body);
        }
        throw new ApiError(422,"MCP_LIMIT","工具调用超过限制。");
    }
}

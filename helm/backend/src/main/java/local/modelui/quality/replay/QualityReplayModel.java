package local.modelui.quality.replay;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.execution.EngineModel;
import local.modelui.integration.model.McpExecution;
import local.modelui.integration.model.McpRegistry;
import local.modelui.integration.model.McpToolPolicy;
import local.modelui.integration.model.ModelToolAdapter;
import local.modelui.integration.model.Providers;
import local.modelui.integration.model.ProvidersModel;
import local.modelui.quality.data.RecoveryData;
import local.modelui.workflow.GraphOps;
import local.modelui.workflow.NodeFields;

/** 模型的每一轮和本轮中的各个工具独立比对。 */
final class QualityReplayModel {
    private final QualityReplayMatcher ctx;
    private final QualityReplayIsolation isolation;
    QualityReplayModel(QualityReplayMatcher ctx) {
        this.ctx=ctx;this.isolation=new QualityReplayIsolation(ctx);
    }

    private static ObjectNode binding(McpRegistry.Tool tool){
        return J.obj("serverId",tool.server().id(),"revision",tool.server().revision(),"toolName",tool.definition().get("name"),
            "definitionDigest",RecoveryData.digest(tool.definition()),"alias",tool.alias());
    }

    private JsonNode modelTurn(String id, String format, Providers.Prepared prepared, ObjectNode body,
                               int round, McpToolPolicy policy, ModelToolAdapter.Review review,
                               Set<String> seen, List<McpRegistry.Call> verified) {
        var offered=J.arr();
        for(var tool:prepared.tools())offered.add(binding(tool));
        return ctx.call(id,"llm",prepared.model(),round,body.deepCopy(),
                offered.isEmpty()?null:J.obj("offered",offered),()->{
            var response=ctx.q.providers().model().call(prepared.binding(),body,format,ctx::cancelled,
                    prepared.strict(),prepared.toolPolicy().isObject(),prepared.examples());
            if(response.error()!=null) {
                McpExecution.checkTurn(prepared,policy,review,response,round,seen,true);
                throw response.error();
            }
            return J.obj("text",response.text(),"message",response.toolMessage(),"receipt",response.receipt());
        },data->{
            var reply=new ProvidersModel.Reply(ProvidersModel.emptyReceipt(),data.path("text").asText(""),
                    data.hasNonNull("message")?data.get("message"):null,null);
            verified.addAll(McpExecution.checkTurn(prepared,policy,review,reply,round,seen,true));
        });
    }

    GraphOps.Step execute(ObjectNode node,ObjectNode context,JsonNode profile){
        String id=node.path("id").asText(),format=GraphOps.field(node,"format");
        var prepared=ctx.q.providers().prepare(node,context,profile);
        ObjectNode body=prepared.body().deepCopy();
        Set<String> seen=new HashSet<>();
        var policy=new McpToolPolicy(prepared.toolPolicy());
        boolean enhanced=prepared.toolPolicy().isObject();
        ModelToolAdapter.Review review=null;
        for(int round=1;round<=5;round++){
            JsonNode data;
            var verified=new ArrayList<McpRegistry.Call>();
            try {
                data=modelTurn(id,format,prepared,body,round,policy,review,seen,verified);
                review=null;
            } catch(ApiError error) {
                ctx.check();
                if(prepared.switchTrigger(round,seen.isEmpty(),error)!=null){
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
            var modelCall=ctx.decisions.get(ctx.decisions.size()-1);
            // 保留原有回放隔离和证据，不使用在线写入的幂等记录。
            ProvidersModel.appendAssistant(body,message,prepared.provider());
            for(var request:verified){
                var tool=request.tool();
                String target=tool.ref();
                var evidence=binding(tool).put("requestId",request.id());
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

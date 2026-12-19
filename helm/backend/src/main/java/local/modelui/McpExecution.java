package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.CancellationException;
import java.util.function.BooleanSupplier;

final class McpExecution {
    private final ProvidersHttp http;
    private final ProvidersModel model;
    private final McpRegistry registry;
    McpExecution(ProvidersHttp http,ProvidersModel model,McpRegistry registry){this.http=http;this.model=model;this.registry=registry;}
    private record Call(String id,McpRegistry.Tool tool,JsonNode args){}
    private static List<Call> calls(JsonNode requests,List<McpRegistry.Tool> selected,Set<String> seen,McpToolPolicy policy) {
        List<Call> validated=new ArrayList<>();
        for(JsonNode call:requests){
            String id=call.path("id").asText("");
            if(!call.path("id").isTextual() || id.isEmpty() || id.getBytes(StandardCharsets.UTF_8).length>256 || !seen.add(id))
                throw new ApiError(422,"MCP_CALL_INVALID","模型返回空或重复的工具调用编号。");
            McpRegistry.Tool tool=selected.stream().filter(t->"function".equals(call.path("type").textValue()) && t.alias().equals(call.path("function").path("name").textValue())).findFirst()
                .orElseThrow(()->new ApiError(422,"MCP_NOT_SELECTED","模型请求了当前节点未选择的工具。"));
            JsonNode args=policy.arguments(call.path("function").path("arguments").asText(""),tool.definition().path("inputSchema"),
                    "工具参数不是完整对象，或不符合所选工具的输入约束。");
            GraphOps.recordLimit(args);validated.add(new Call(id,tool,args));
        }
        return validated;
    }

    private JsonNode invoke(Call call,BooleanSupplier cancelled){
        McpSession session;
        try{session=McpSession.open(call.tool.server(),http,cancelled);}
        catch(ApiError e){throw e.detail("beforeTool",J.tree(true));}
        try(session){
            JsonNode result=session.send("tools/call",J.obj("name",call.tool.definition().path("name"),"arguments",call.args),true);
            if(!result.path("content").isArray())throw new ApiError(422,"MCP_PROTOCOL","工具响应缺少 content 数组。");
            GraphOps.recordLimit(result);return result;
        }
    }
    private JsonNode tracked(Call call,int round,BooleanSupplier cancelled){
        String ref=call.tool.server().id+"/"+call.tool.definition().path("name").asText();
        for(int n=0;;n++){
            if(cancelled.getAsBoolean())throw new CancellationException();
            try(var attempt=QualityTrace.begin("mcp",ref,call.args,round)){
                attempt.link(call.id);
                try{
                    JsonNode result=invoke(call,cancelled);
                    attempt.finish(result,result.path("isError").asBoolean()?new ApiError(422,"MCP_TOOL_ERROR","工具执行失败。"):null);
                    return result;
                }catch(ApiError ex){
                    var error=ex.data();
                    boolean beforeTool=error.path("beforeTool").asBoolean();
                    attempt.finish(beforeTool?J.obj("delivery","notSent"):
                        "MCP_TRANSPORT".equals(ex.code)?J.obj("delivery","unknown"):null,ex);
                    // 仅对首次握手的临时网关错误重新建连。业务请求一经派发就不自动重发。
                    if(n>0||!QualityTrace.online()||!beforeTool||!Set.of(502,503,504).contains(error.path("upstreamStatus").asInt()))throw ex;
                }
            }
        }
    }
    Providers.Outcome run(Providers.Prepared prepared,String run,ObjectNode node,BooleanSupplier cancelled){
        String nodeId=node.path("id").asText();
        Set<String> seen=new HashSet<>();
        var policy=new McpToolPolicy(prepared.toolPolicy());
        ObjectNode body=prepared.body().deepCopy(),receipt=ProvidersModel.emptyReceipt();
        try {
            ModelToolAdapter.Review review=null;
            for(int round=0;round<=4;round++){
                if(cancelled.getAsBoolean())throw new CancellationException();
                try(var attempt=QualityTrace.begin("llm",prepared.model(),body,round+1)){
                var reply=model.call(prepared.binding(),body,GraphOps.field(node,"format"),cancelled,
                        prepared.strict(),prepared.toolPolicy().isObject());
                receipt=reply.receipt();
                try {
                    policy.checkReply(reply);
                    if(review!=null)review.check(reply);
                    review=null;
                }catch(ApiError mismatch){
                    receipt.putNull("responseText");
                    attempt.finish(null,mismatch);
                    throw mismatch;
                }
                var local=J.obj("text",reply.text(),"message",reply.toolMessage(),"receipt",receipt);
                attempt.finish(local,reply.error());
                // 只对首轮正文阻断切换一次。已派发的工具不可随模型请求一起重放。
                if (round == 0 && seen.isEmpty() && prepared.backup() != null && reply.error() != null
                        && "MODEL_TOOL_BLOCKED".equals(reply.error().code)) {
                    if (cancelled.getAsBoolean()) throw new CancellationException();
                    var next = prepared.backup().get();
                    registry.log(run, nodeId, "model.continued", J.obj(
                            "round", 2, "reason", "guardFallback", "from", prepared.id(), "to", next.id(),
                            "blockedReason", reply.error().data().path("blockReason")));
                    prepared = next;
                    body = next.body().deepCopy();
                    continue;
                }
                if(round==0 && !prepared.strict() && prepared.binding().verifyTextTools && reply.error() instanceof ModelToolAdapter.Review candidate){
                    candidate.prepare(body,prepared.tools(),policy);
                    review=candidate;
                    registry.log(run,nodeId,"model.continued",J.obj("round",2,"reason","toolRecheck",
                            "previousCompletionId",receipt.path("completionId"),"previousUsage",receipt.path("usage")));
                    continue;
                }
                if(reply.error()!=null)return new Providers.Outcome(null,receipt,reply.error(),prepared);
                JsonNode message=reply.toolMessage();
                if(message==null)return new Providers.Outcome(reply.text(),receipt,null,prepared);
                JsonNode requests=message.path("tool_calls");
                if(round==4 || seen.size()+requests.size()>8)throw new ApiError(422,"MCP_LIMIT","已达到工具调用轮数或数量上限。");
                // 先验证整批调用，再执行任何一个工具。
                List<Call> validated=calls(requests,prepared.tools(),seen,policy);
                ProvidersModel.appendAssistant(body,message,prepared.provider());
                for(Call call:validated){
                    if(cancelled.getAsBoolean())throw new CancellationException();
                    ObjectNode entry=J.obj("callId",call.id,"server",call.tool.server().name,"tool",call.tool.definition().path("name"),"arguments",call.args,"round",round+1);
                    registry.log(run,nodeId,"mcp.started",entry);
                    JsonNode result;
                    try{
                        result=tracked(call,round+1,cancelled);
                        if(prepared.toolPolicy().isObject() && result.has("isError") && !result.path("isError").isBoolean())
                            throw new ApiError(422,"MCP_PROTOCOL","工具响应中的 isError 须为布尔值。");
                    }
                    catch(ApiError err){
                        entry.set("error",err.data());registry.log(run,nodeId,"mcp.failed",entry,call.tool());throw err;
                    }
                    boolean failed=result.path("isError").isBoolean() && result.path("isError").booleanValue();
                    entry.set("result",result);registry.log(run,nodeId,failed?"mcp.failed":"mcp.succeeded",entry,call.tool());
                    if(failed)throw new ApiError(422,"MCP_TOOL_ERROR","MCP 工具返回执行错误，详情见节点调用记录。");
                    policy.succeeded(result);
                    ProvidersModel.appendTool(body,call.id,result);
                }
                }
                GraphOps.recordLimit(body);
                registry.log(run,nodeId,"model.continued",J.obj("round",round+2,"previousCompletionId",receipt.path("completionId"),"previousUsage",receipt.path("usage")));
            }
            throw new ApiError(422,"MCP_LIMIT","工具循环已达到上限。");
        } catch(ApiError err){
            if(err.code.equals("STORE_UNAVAILABLE") || err.code.equals("STATE_CONFLICT"))throw err;
            return new Providers.Outcome(null,receipt,err,prepared);
        }
    }
}

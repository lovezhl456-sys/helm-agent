package local.modelui.integration.model;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.CancellationException;
import java.util.function.BiFunction;
import java.util.function.BooleanSupplier;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.execution.trace.CallTrace;
import local.modelui.integration.model.McpRegistry.Call;
import local.modelui.workflow.GraphOps;

public final class McpExecution {
    private final ProvidersHttp http;
    private final ProvidersModel model;
    private final McpRegistry registry;
    McpExecution(ProvidersHttp http,ProvidersModel model,McpRegistry registry){this.http=http;this.model=model;this.registry=registry;}
    private static List<Call> calls(JsonNode requests,List<McpRegistry.Tool> selected,Set<String> seen,
                            BiFunction<String,JsonNode,JsonNode> parse) {
        List<Call> validated=new ArrayList<>();
        for(JsonNode call:requests){
            String id=call.path("id").asText("");
            if(!call.path("id").isTextual() || id.isBlank() || id.getBytes(StandardCharsets.UTF_8).length>256 || !seen.add(id))
                throw new ApiError(422,"MCP_CALL_INVALID","模型返回空或重复的工具调用编号。");
            McpRegistry.Tool tool=selected.stream().filter(t->"function".equals(call.path("type").textValue()) && t.alias().equals(call.path("function").path("name").textValue())).findFirst()
                .orElseThrow(()->new ApiError(422,"MCP_NOT_SELECTED","模型请求了当前节点未选择的工具。"));
            JsonNode args=parse.apply(call.path("function").path("arguments").asText(""),tool.definition().path("inputSchema"));
            GraphOps.recordLimit(args);validated.add(new Call(id,tool,args));
        }
        return validated;
    }

    // 整批核对完成后才提交编号，拒绝的第一批不能污染备用模型的编号集合。
    public static List<Call> checkTurn(Providers.Prepared prepared, McpToolPolicy policy, ModelToolAdapter.Review review,
                                 ProvidersModel.Reply reply, int round, Set<String> seen, boolean replay) {
        policy.checkReply(reply);
        if (review!=null) review.check(reply);
        if (reply.error()!=null) throw reply.error();
        if (reply.toolMessage()==null) return List.of();
        var requests=reply.toolMessage().path("tool_calls");
        if (round==5 || seen.size()+requests.size()>8)
            throw new ApiError(422,"MCP_LIMIT","已达到工具调用轮数或数量上限。");
        var pending=new HashSet<>(seen);
        // 自动模式也可以开启参数错误切换。此时回放须在模型轮次整批检查，不能等到逐笔执行工具。
        boolean deferred=replay && !prepared.hasTrigger("invalidArguments") && !prepared.toolPolicy().isObject();
        var verified=calls(requests,prepared.tools(),pending,deferred?policy::replayArguments:policy::callArguments);
        prepared.inputs().verify(verified);
        if (replay) McpOperations.checkReplay(prepared.toolPolicy(),verified);
        seen.addAll(pending);
        return verified;
    }

    private JsonNode invoke(Call call,BooleanSupplier cancelled,McpOperations batch,boolean uniqueReceipt){
        McpSession session;
        try{session=McpSession.open(call.tool().server(),http,cancelled);}
        catch(ApiError e){throw e.detail("beforeTool",J.tree(true));}
        try(session){
            if (cancelled.getAsBoolean()) throw new CancellationException();
            batch.dispatch(call);
            JsonNode result=session.send("tools/call",J.obj("name",call.tool().definition().path("name"),"arguments",call.args()),true,uniqueReceipt);
            if(!result.path("content").isArray())throw new ApiError(422,"MCP_PROTOCOL","工具响应缺少 content 数组。");
            GraphOps.recordLimit(result);return result;
        }
    }
    private JsonNode tracked(Call call,int round,BooleanSupplier cancelled,McpOperations batch,boolean uniqueReceipt){
        String ref=call.tool().ref();
        for(int n=0;;n++){
            if(cancelled.getAsBoolean())throw new CancellationException();
            try(var attempt=CallTrace.begin("mcp",ref,call.args(),round)){
                attempt.link(call.id());
                try{
                    JsonNode result=invoke(call,cancelled,batch,uniqueReceipt);
                    attempt.finish(result,result.path("isError").asBoolean()?new ApiError(422,"MCP_TOOL_ERROR","工具执行失败。"):null);
                    return result;
                }catch(ApiError ex){
                    var error=ex.data();
                    boolean beforeTool=error.path("beforeTool").asBoolean();
                    attempt.finish(beforeTool?J.obj("delivery","notSent"):
                        "MCP_TRANSPORT".equals(ex.code)?J.obj("delivery","unknown"):null,ex);
                    // 仅对首次握手的临时网关错误重新建连。业务请求一经派发就不自动重发。
                    if(n>0||!CallTrace.online()||!beforeTool||!Set.of(502,503,504).contains(error.path("upstreamStatus").asInt()))throw ex;
                }
            }
        }
    }

    private void dispatch(String run,String nodeId,int round,Providers.Prepared prepared,McpToolPolicy policy,
                          List<Call> validated,ObjectNode body,BooleanSupplier cancelled) {
        try (var batch=McpOperations.reserve(registry,http,run,nodeId,prepared.toolPolicy(),validated,cancelled)) {
            for (Call call:validated) {
                if(cancelled.getAsBoolean())throw new CancellationException();
                var tool=call.tool();
                var entry=J.obj("callId",call.id(),"server",tool.server().name,"tool",tool.definition().path("name"),
                        "arguments",call.args(),"round",round);
                registry.log(run,nodeId,"mcp.started",entry);
                JsonNode result;
                try {
                    result=tracked(call,round,cancelled,batch,policy.uniqueReceipt());
                    if(prepared.toolPolicy().isObject() && result.has("isError") && !result.path("isError").isBoolean())
                        throw new ApiError(422,"MCP_PROTOCOL","工具响应中的 isError 须为布尔值。");
                } catch(ApiError err) {
                    entry.set("error",err.data());
                    registry.log(run,nodeId,"mcp.failed",entry,tool);
                    throw err;
                }
                boolean failed=result.path("isError").isBoolean() && result.path("isError").booleanValue();
                entry.set("result",result);
                registry.log(run,nodeId,failed?"mcp.failed":"mcp.succeeded",entry,tool);
                if(failed)throw new ApiError(422,"MCP_TOOL_ERROR","MCP 工具返回执行错误，详情见节点调用记录。");
                policy.succeeded(result);
                batch.confirm(call);
                ProvidersModel.appendTool(body,call.id(),result);
            }
        }
    }

    Providers.Outcome run(Providers.Prepared prepared,String run,ObjectNode node,BooleanSupplier cancelled){
        String nodeId=node.path("id").asText();
        String primaryError=null;
        Set<String> seen=new HashSet<>();
        var policy=new McpToolPolicy(prepared.toolPolicy());
        ObjectNode body=prepared.body().deepCopy(),receipt=ProvidersModel.emptyReceipt();
        try {
            ModelToolAdapter.Review review=null;
            for(int round=0;round<=4;round++){
                if(cancelled.getAsBoolean())throw new CancellationException();
                List<Call> validated;
                try(var attempt=CallTrace.begin("llm",prepared.model(),body,round+1)){
                    var reply=model.call(prepared.binding(),body,GraphOps.field(node,"format"),cancelled,
                            prepared.strict(),prepared.toolPolicy().isObject(),prepared.examples());
                    receipt=reply.receipt();
                    try {
                        validated=checkTurn(prepared,policy,review,reply,round+1,seen,false);
                        review=null;
                    } catch(ApiError error) {
                        receipt.putNull("responseText");
                        attempt.finish(null,error);
                        String trigger=prepared.switchTrigger(round+1,seen.isEmpty(),error);
                        if (trigger!=null) {
                            if (cancelled.getAsBoolean()) throw new CancellationException();
                            var next=prepared.backup().get();
                            primaryError=error.code;
                            registry.log(run,nodeId,"model.continued",J.obj("round",2,"reason","guardFallback",
                                    "from",prepared.id(),"to",next.id(),"trigger",trigger,"errorCode",error.code,
                                    "blockedReason",error.data().get("blockReason")));
                            prepared=next;
                            body=next.body().deepCopy();
                            continue;
                        }
                        if (prepared.canReview(round+1) && error instanceof ModelToolAdapter.Review candidate) {
                            candidate.prepare(body,prepared.tools(),policy);
                            review=candidate;
                            registry.log(run,nodeId,"model.continued",J.obj("round",2,"reason","toolRecheck",
                                    "previousCompletionId",receipt.path("completionId"),"previousUsage",receipt.path("usage")));
                            continue;
                        }
                        throw error;
                    }
                    attempt.finish(J.obj("text",reply.text(),"message",reply.toolMessage(),"receipt",receipt),null);
                    if(reply.toolMessage()==null)return new Providers.Outcome(reply.text(),receipt,null,prepared,primaryError);
                    ProvidersModel.appendAssistant(body,reply.toolMessage(),prepared.provider());
                }
                dispatch(run,nodeId,round+1,prepared,policy,validated,body,cancelled);
                GraphOps.recordLimit(body);
                registry.log(run,nodeId,"model.continued",J.obj("round",round+2,"previousCompletionId",receipt.path("completionId"),"previousUsage",receipt.path("usage")));
            }
            throw new ApiError(422,"MCP_LIMIT","工具循环已达到上限。");
        } catch(ApiError err){
            if(err.code.equals("STORE_UNAVAILABLE") || err.code.equals("STATE_CONFLICT"))throw err;
            return new Providers.Outcome(null,receipt,err,prepared,primaryError);
        }
    }
}

package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.*;
import java.util.concurrent.CancellationException;
import static local.modelui.QualityRecovery.*;

/** 历史调用只限当前案例。相同 MD5 不能在不同分支、目标、轮次之间借用。 */
final class QualityReplayMatcher {
    @FunctionalInterface interface Invoke { JsonNode call(); }
    record Match(String reason,JsonNode history){}
    final Quality q;
    final ObjectNode batch, side;
    final JsonNode history;
    final ArrayNode decisions=J.arr();
    private final Set<String> selected=new HashSet<>();
    private final Map<String,Integer> occurrences=new HashMap<>();
    private final ArrayNode prior;
    private final Map<String,String> paths=new HashMap<>();
    private long lastCheck;

    QualityReplayMatcher(Quality q,ObjectNode batch,ObjectNode side,JsonNode detail,JsonNode graph){
        for(var n:graph.path("nodes")){
            String id=n.path("id").asText();
            String flow=n.path("config").path("origin").path("workflowId").asText("");
            paths.put(id,flow.isBlank()?id:flow+"/"+id);
        }
        this.q=q;this.batch=batch;this.side=side;this.history=detail;
        for(var node:batch.path("selectedNodes"))selected.add(nodeId(node));
        prior=q.db.read(c->QualityStore.list(c,"decisions",side.path("agentId").asText(),side.path("id").asText()));
    }
    static String nodeId(JsonNode entry){
        if(entry.isTextual())return entry.asText();
        JsonNode p=entry.path("nodePath");
        if(p.isArray()&&!p.isEmpty())return p.path(p.size()-1).asText();
        return entry.path("nodeId").asText("");
    }
    boolean cancelled(){
        if(Thread.currentThread().isInterrupted())return true;
        if(Db.now()-lastCheck<15)return false;
        lastCheck=Db.now();
        return q.db.read(c->Db.one(c,"SELECT 1 FROM quality_batches WHERE id=? AND state='running'",
            batch.path("id").asText())==null);
    }
    void check(){if(cancelled())throw new CancellationException();}

    private Match compare(JsonNode calls,boolean force,String node,String type,String target,int round,int occurrence,String md5){
        int n=0;
        for(var call:calls) {
            if(!side.path("agentId").equals(call.path("agentId"))||!side.path("originalRunId").equals(call.path("runId"))
                    ||!paths.getOrDefault(node,node).equals(call.path("instancePath").asText())
                    ||!node.equals(call.path("nodeId").asText())||!type.equals(call.path("type").asText())
                    ||!target.equals(call.path("targetId").asText())||round!=call.path("round").asInt(1)
                    ||!call.path("selectedAttempt").asBoolean(false))continue;
            if(n++!=occurrence)continue;
            if(force)return new Match("selected",call);
            if(!call.hasNonNull("result")||!call.hasNonNull("input")||!call.hasNonNull("inputMd5")
                ||!call.path("reusable").asBoolean(false)
                ||!call.path("inputMd5").asText().equals(QualityStore.md5(call.get("input")))
                ||!"succeeded".equals(call.path("status").asText()))return new Match("missing",call);
            return new Match(md5.equals(call.path("inputMd5").asText())?"matched":"changed",call);
        }
        return new Match(force?"selected":"missing",null);
    }

    JsonNode call(String node,String type,String target,int round,JsonNode input,Invoke execute) {
        return call(node,type,target,round,input,null,execute);
    }

    JsonNode call(String node,String type,String target,int round,JsonNode input,ObjectNode evidence,Invoke execute) {
        check();
        String md5=QualityStore.md5(input);
        int index=decisions.size();
        int occurrence=occurrences.merge(J.json(J.arr(node,type,target,round)),1,Integer::sum)-1;
        if(index<prior.size()){
            JsonNode done=prior.path(index);
            if(!done.path("nodeId").asText().equals(node)||!done.path("inputMd5").asText().equals(md5)
                ||!done.path("targetId").asText().equals(target)||!done.path("type").asText().equals(type)
                ||done.path("round").asInt()!=round)throw conflict("上次中断留下的轨迹与本次上下文不符。");
            // 已经记录的调用失败也是一条回执。恢复后由节点的降级策略承接，不能重新派发。
            if("failed".equals(done.path("status").asText()) && done.path("error").hasNonNull("code")){
                decisions.add(done);
                var priorError=done.path("error");
                var error=new ApiError(422,priorError.path("code").asText(),priorError.path("message").asText());
                priorError.properties().forEach(field->error.detail(field.getKey(),field.getValue()));
                throw error;
            }
            if(!done.has("result"))throw conflict("上次中断留下的轨迹缺少调用回执。");
            decisions.add(done);
            return done.get("result").deepCopy();
        }
        var match=compare(history.path("calls"),selected.contains(node),node,type,target,round,occurrence,md5);
        ObjectNode row=entity(batch.path("agentId").asText(),"callId",side.path("id").asText(),"succeeded");
        row.put("index",index).put("nodeId",node).put("type",type).put("targetId",target).put("round",round)
            .put("selected",selected.contains(node)).put("inputMd5",md5).put("reason",match.reason());
        row.put("instancePath",paths.getOrDefault(node,node)).put("occurrence",occurrence);
        row.set("nodePath",J.arr(node));row.set("input",input);row.set("side",side.get("side"));
        if(match.history()!=null){
            row.set("historicalCallId",match.history().get("callId"));
            row.set("historicalInputMd5",match.history().get("inputMd5"));
            row.set("historicalInput",match.history().get("input"));
            row.set("historicalAttempt",match.history().get("attempt"));
        }
        JsonNode result;
        try{
            if("matched".equals(match.reason())){
                row.put("resultSource","history");result=match.history().get("result").deepCopy();
            }else{
                row.put("resultSource","executed");
                // 只记录本次实际送达的定义与调用去向。历史复用不得附上当前版本的凭证。
                if(evidence!=null)row.set("toolEvidence",evidence);
                result=execute.call();
                if(("api".equals(type)||"mcp".equals(type))&&result!=null&&result.isObject()&&result.has("_replaySource")){
                    row.put("resultSource",result.path("_replaySource").asText());
                    row.set("simulationReceipt",result.get("_simulationReceipt"));
                    result=result.get("data");
                }
            }
            if(result==null||result.isMissingNode())throw ApiError.invalid("调用缺少可以采用的返回。");
            row.set("result",result);
            if("mcp".equals(type)&&!QualityToolEvidence.successful(result))
                throw new ApiError(422,"MCP_TOOL_ERROR","工具回放返回错误或缺少有效内容。");
        }catch(ApiError e){
            if("SIMULATION_INVALID".equals(e.data().path("code").asText()))row.put("resultSource","simulated");
            row.put("status","failed").set("error",e.data());persist(row);throw e;
        }
        persist(row);return result.deepCopy();
    }

    private void persist(ObjectNode row) {
        q.db.tx(c->{
            ArchiveRetention.requireContent(QualityStore.require(c,"cases",side.path("id").asText()));
            return QualityStore.save(c,"decisions",row);
        });
        decisions.add(row);
        lastCheck=0;check();
    }
}

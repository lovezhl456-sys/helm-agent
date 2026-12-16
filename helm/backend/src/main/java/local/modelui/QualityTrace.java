package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.*;
import java.sql.*;
import java.util.*;
import java.util.concurrent.CancellationException;
import static local.modelui.QualityStore.*;

/** 在请求的真实派发边界记录证据。每个并行分支独立安装上下文，退出节点时无条件清理。 */
final class QualityTrace implements AutoCloseable {
    private static final ThreadLocal<QualityTrace> CURRENT=new ThreadLocal<>();
    private final Quality q;
    private final String run;
    private final JsonNode node;
    private QualityTrace(Quality q,String run,JsonNode node){this.q=q;this.run=run;this.node=node;}
    static boolean dispatch(Quality q,String run){
        return q.db.tx(c->{
            EngineTransitions.active(c,run);
            if(q.operations.stopped(c,run))return false;
            var r=require(c,"requests",run);
            if(!r.hasNonNull("exposedAt")){
                q.operations.exposed(c,r);
                r.put("exposedAt",Db.stamp(Db.now()));
            }
            r.put("status","running");
            save(c,"requests",r);
            return true;
        });
    }
    static QualityTrace attach(Quality q,String run,ObjectNode node,JsonNode profile){
        if(!profile.path("qualityRun").asBoolean())return null;
        var trace=new QualityTrace(q,run,node);
        CURRENT.set(trace);
        return trace;
    }
    static boolean online(){return CURRENT.get()!=null;}
    @Override public void close(){CURRENT.remove();}
    static Attempt begin(String type,String target,JsonNode input,int round){
        QualityTrace trace=CURRENT.get();
        if(trace==null)return new Attempt(null,null);
        String run=trace.run;
        String nodeId=trace.node.path("id").asText();
        var ctx=trace.q.db.tx(c->{
            EngineTransitions.active(c,run);
            if(trace.q.operations.stopped(c,run))return null;
            var req=require(c,"requests",run);
            String path=path(trace.node);
            String attempt=id();
            var row=J.obj("id",attempt,"agentId",req.get("agentId"),"runId",run,"parentId",run,
                "nodeId",nodeId,"targetId",target,"type",type,"instancePath",path,"origin",trace.node.path("config").get("origin"),
                "releaseId",req.get("releaseId"),"attemptId",attempt,"round",round,"input",input.deepCopy(),
                "inputMd5",md5(input),"attempt",1,"selectedAttempt",false,"reusable",false,
                "resultSource","executed","status","dispatching","startedAt",Db.stamp(Db.now()));
            var config=trace.node.path("config");
            String field=switch(type){case "llm" -> "messages";case "knowledge" -> "query";case "mcp" -> "arguments";default -> "bindings";};
            row.put("sourceRef",nodeId+"."+field);
            if(input.hasNonNull("operationId"))row.set("operationId",input.get("operationId"));
            for(String key:List.of("functionVersion","apiRevision"))if(config.has(key))row.set(key,config.get(key));
            // 同轮可调用同一工具多次，先按顺序找到实例，再确定该实例的尝试编号。
            var last=Db.one(c,"SELECT doc FROM quality_calls WHERE parent_id=? AND json_extract(doc,'$.instancePath')=? "+
                "AND json_extract(doc,'$.type')=? AND json_extract(doc,'$.targetId')=? AND json_extract(doc,'$.round')=? ORDER BY rowid DESC LIMIT 1",
                run,path,type,target,round);
            if(last!=null&&"failed".equals(Checks.decoded(last,"doc").path("status").asText())){
                var old=Checks.decoded(last,"doc");
                row.set("callId",old.get("callId"));row.put("attempt",old.path("attempt").asInt()+1);
            }else row.put("callId",id());
            return save(c,"calls",row);
        });
        if(ctx==null){
            trace.q.engine.cancel(run);
            throw new CancellationException();
        }
        return new Attempt(trace,ctx);
    }
    static final class Attempt implements AutoCloseable {
        final QualityTrace trace;
        final ObjectNode row;
        boolean done;
        Attempt(QualityTrace trace,ObjectNode row){this.trace=trace;this.row=row;}
        void link(String externalId){if(row!=null)row.put("providerCallId",externalId);}
        void finish(JsonNode result,ApiError error){
            if(trace==null||done)return;
            boolean unknown=result!=null&&"unknown".equals(result.path("delivery").asText());
            String status=unknown?"unknown":error==null?"succeeded":"failed";
            row.put("status",status).put("endedAt",Db.stamp(Db.now())).put("selectedAttempt",error==null&&!unknown)
                .put("reusable",error==null&&!unknown&&result!=null&&!result.isNull());
            if(result!=null){
                row.set("result",result.deepCopy());
                for(JsonNode source:List.of(result,result.path("mapped"),result.path("response"),result.path("structuredContent"))){
                    if(source.path("operationId").isValueNode()&&!source.path("operationId").asText("").isBlank()){
                        row.set("operationId",source.get("operationId"));break;
                    }
                }
            }
            if(error!=null)row.set("error",error.data());
            trace.q.db.tx(c->{
                var old=require(c,"calls",row.path("id").asText());
                if("dispatching".equals(old.path("status").asText()))save(c,"calls",row);
                return null;
            });
            done=true;
        }
        @Override public void close(){
            if(trace!=null&&!done)finish(J.obj("delivery","unknown"),new ApiError(422,"DELIVERY_UNKNOWN","没有收到可确认为成功的回执。"));
        }
    }
    private static String path(JsonNode n){
        var origin=n.path("config").path("origin");
        return (origin.hasNonNull("workflowId")?origin.path("workflowId").asText()+"/":"")+n.path("id").asText();
    }
    static void event(Connection c,String run,String kind)throws SQLException{
        boolean terminal=Set.of("run.succeeded","run.failed","run.cancelled").contains(kind);
        if(!terminal&&!Set.of("run.waiting_approval","edge.breakpoint_hit","run.queued").contains(kind))return;
        var request=get(c,"requests",run);
        if(request==null)return;
        var h=Runs.head(c,run);
        String state=h.path("status").asText();
        if(state.equals("queued")&&state.equals(request.path("status").asText()))return;
        request.put("status",state);
        if(terminal){
            request.set("terminalMs",h.get("terminal_ms"));
            request.set("outputs",h.hasNonNull("outputs_json")?Checks.decoded(h,"outputs_json"):J.arr());
            request.set("error",Checks.decoded(h,"error_json"));
            var session=require(c,"sessions",request.path("sessionKey").asText());
            if(run.equals(session.path("lastRunId").asText())){
                session.put("lastActivityMs",h.path("terminal_ms").asLong());
                save(c,"sessions",session);
            }
            for(var pending:Db.all(c,"SELECT doc FROM quality_calls WHERE parent_id=? AND state='dispatching'",run)){
                var attempt=(ObjectNode)Checks.decoded(pending,"doc");
                attempt.put("status","unknown").put("delivery","unknown").put("endedAt",Db.stamp(Db.now()));
                save(c,"calls",attempt);
            }
        }
        save(c,"requests",request);
        if(!"queued".equals(state))for(var step:steps(c,request,h))save(c,"steps",(ObjectNode)step);
        if(terminal)QualityJobs.enqueue(c,request);
    }
    static ArrayNode steps(Connection c,ObjectNode request,ObjectNode h)throws SQLException{
        ArrayNode captured=J.arr();
        String run=request.path("runId").asText();
        Map<String,JsonNode> nodes=new HashMap<>();
        Checks.decoded(h,"graph_json").path("nodes").forEach(n->nodes.put(n.path("id").asText(),n));
        Map<String,ArrayNode> edges=new HashMap<>();
        for(var edge:Db.all(c,"SELECT from_node,edge_id FROM taken_edges WHERE run_id=? ORDER BY rowid",run))
            edges.computeIfAbsent(edge.path("from_node").asText(),x->J.arr()).add(edge.get("edge_id"));
        for(var n:Db.all(c,"""
            SELECT n.*, ev.first_seq,ev.last_seq FROM run_nodes n LEFT JOIN
                (SELECT node_id,min(seq) AS first_seq,max(seq) AS last_seq FROM run_events
                 WHERE run_id=? AND node_id IS NOT NULL GROUP BY node_id) ev ON ev.node_id=n.node_id
            WHERE n.run_id=? AND n.status!='pending' ORDER BY ev.first_seq IS NULL,ev.first_seq,n.ordinal
            """,run,run)){
            String k=n.path("node_id").asText();
            var src=nodes.get(k);
            if(src==null)continue;
            var step=J.obj("id",J.hash(J.arr(run,k)),"instancePath",path(src),"agentId",request.get("agentId"),"parentId",run,
                "runId",run,"nodeId",k,"name",src.get("name"),"type",src.get("type"),"status",n.get("status"),
                "ordinal",n.get("ordinal"),"origin",src.path("config").get("origin"),"edgeIds",edges.getOrDefault(k,J.arr()),
                "startedAt",Checks.stamp(n,"started_ms"),"endedAt",Checks.stamp(n,"ended_ms"),
                "input",Checks.decoded(n,"input_json"),"output",Checks.decoded(n,"output_json"),"error",Checks.decoded(n,"error_json"));
            step.set("firstSeq",n.get("first_seq"));step.set("lastSeq",n.get("last_seq"));
            captured.add(step);
        }
        return captured;
    }
}

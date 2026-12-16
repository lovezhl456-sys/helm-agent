package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.*;
import java.nio.charset.StandardCharsets;
import java.sql.*;
import java.util.*;
import static local.modelui.Checks.*;
import static local.modelui.Db.*;

final class Runs {
    static final String DEGRADED = "EXISTS(SELECT 1 FROM run_events e WHERE e.run_id=n.run_id AND e.node_id=n.node_id AND e.kind='node.degraded') AS degraded";
    final Db db; final Providers providers; final Engine engine;
    Runs(Db db,Providers providers,Engine engine){this.db=db;this.providers=providers;this.engine=engine;}
    static ApiError missing(){return new ApiError(404,"RUN_NOT_FOUND","未找到运行，或该运行已过保存期。");}
    static ApiError nodeMissing(){return new ApiError(404,"NODE_NOT_FOUND","该运行没有此节点。");}
    static ObjectNode head(Connection c,String run)throws SQLException {
        var row=one(c,"SELECT * FROM runs WHERE id=?",run);if(row==null)throw missing();return row;
    }
    static ObjectNode summary(JsonNode r){
        var o=J.obj("runId",r.get("id"),"name",r.get("name"),"status",r.get("status"),"createdAt",Checks.stamp(r,"created_ms"),"updatedAt",Checks.stamp(r,"updated_ms"),"lastSeq",r.get("last_seq"));
        if(r.hasNonNull("workflow_id")){o.set("workflowId",r.get("workflow_id"));o.set("workflowRevision",r.get("workflow_revision"));}
        return o;
    }
    static ObjectNode approval(JsonNode row){return J.obj("approvalId",row.get("id"),"runId",row.get("run_id"),"nodeId",row.get("node_id"),"status",row.get("status"),"prompt",row.get("prompt"),"createdAt",Checks.stamp(row,"created_ms"),"decidedAt",Checks.stamp(row,"decided_ms"));}
    static ObjectNode nodeSummary(JsonNode r,JsonNode n){
        return J.obj("nodeId",n.get("id"),"type",n.get("type"),"name",n.get("name"),"state",r.get("status"),
                "degraded",r.path("degraded").asInt()!=0,"note",r.get("note"),"error",decoded(r,"error_json"));
    }
    Reply submit(String key,JsonNode body){return submit(key,body,null);}
    Reply submit(String key,JsonNode body,Agents.Turn turn){return submit(key,body,turn,null);}
    Reply submit(String key,JsonNode body,Agents.Turn turn,TemplateCheck.Approval approval){
        boolean bound=body.has("workflowId")||body.has("workflowRevision");
        if(bound)fields(body,"graph","input","workflowId","workflowRevision");else fields(body,"graph","input");
        String input=body.path("input").isTextual()?body.path("input").textValue():null;
        if(input==null||GraphOps.trim(input).isEmpty())throw ApiError.invalid("请输入测试问题。");
        if(input.getBytes(StandardCharsets.UTF_8).length>16384)throw new ApiError(413,"LIMIT_EXCEEDED","输入文本超过 16 KiB。").at("input");
        String wf=bound?uuid(id(body,"workflowId")):null;Long rev=bound?positive(body.path("workflowRevision")):null;
        ObjectNode graph=GraphOps.parse(body.path("graph")),request=J.obj("graph",graph,"input",input);
        if(bound){request.put("workflowId",wf);request.put("workflowRevision",rev);}
        if(turn!=null)request.put("sessionId",turn.session()).put("agentId",turn.agent());
        String hash=J.hash(request),gh=J.hash(graph);
        Reply reply=db.tx(c->{
            AgentHistory.checkMessage(c,key);
            var existing=one(c,"SELECT * FROM runs WHERE idempotency_key=?",key);
            if(existing!=null){
                if(turn!=null){
                    ObjectNode prior=Agents.previous(c,key,turn.session(),input);
                    if(prior!=null)return new Reply(200,prior);
                    throw Agents.conflict("该消息编号已占用。");
                }
                if(!hash.equals(id(existing,"request_hash")))throw new ApiError(409,"IDEMPOTENCY_CONFLICT","该提交键已对应不同的图或输入。");
                return new Reply(200,summary(existing));
            }
            if(bound){var current=Workflows.current(c,wf);if(current.path("revision").asLong()!=rev||!gh.equals(J.hash(decoded(current,"graph_json"))))throw Workflows.stale();}
            String agent=turn==null?null:turn.agent();
            engine.capacity.admit(c,RunCapacity.Lane.DEBUG,agent);
            ObjectNode runGraph=graph.deepCopy();
            if(turn!=null)AgentTemplate.checkResources(c,turn.agent(),runGraph);
            else AgentTemplate.checkWorkflowResources(c,wf,runGraph);
            boolean linked=false;
            for(JsonNode n:runGraph.path("nodes"))if(n.path("type").asText().equals("flowSlot"))linked=true;
            if(linked){
                AgentTemplate.expandExplicit(c,runGraph,wf==null?Set.of():Set.of(wf));
                runGraph=GraphOps.parse(runGraph);
            }
            AgentTemplate.prepareRun(c,wf,runGraph,turn!=null);
            TeamAccess.graph(runGraph);
            GraphOps.order(runGraph);
            engine.capacity.reserveWait(c,RunCapacity.Lane.DEBUG,agent,runGraph);
            JsonNode profile=providers.profile(runGraph);
            if(approval!=null)approval.requireReady(c,providers,runGraph,profile);
            else if(runGraph.has("sourceScene")){
                // 旧画布直接提交标明模板来源的图也不得绕过缺失依赖检查。
                TemplateCheck.requireDependencies(c,providers,runGraph,profile);
            }
            if(turn!=null){
                if(!profile.isObject())profile=J.obj();
                Agents.attachConversation(c,turn,(ObjectNode)profile);
                AgentScopes.attach(c,(ObjectNode)profile,"debug:"+turn.session());
            }
            engine.apis.freeze(c,runGraph);
            String run=UUID.randomUUID().toString();
            enqueue(c,run,key,hash,runGraph,input,profile,wf,rev);
            if(turn!=null)exec(c,"INSERT INTO agent_turns(id,session_id,run_id,agent_revision) VALUES(?,?,?,?)",key,turn.session(),run,turn.agentRevision());
            return new Reply(202,summary(head(c,run)));
        });
        if(reply.status()==202)engine.wake();return reply;
    }
    static void enqueue(Connection c,String run,String key,String hash,ObjectNode runGraph,String input,JsonNode profile,String wf,Long rev)throws SQLException{
            long t=now();
            var order=GraphOps.order(runGraph);
            exec(c,"""
                INSERT INTO runs(id,idempotency_key,request_hash,graph_hash,name,graph_json,input_text,engine_version,
                model_profile_json,status,created_ms,queued_ms,updated_ms,workflow_id,workflow_revision)
                VALUES(?,?,?,?,?,?,?,?,?,'queued',?,?,?,?,?)
                """,run,key,hash,J.hash(runGraph),id(runGraph,"name"),J.json(runGraph),input,"v1.0",J.json(profile),t,t,t,wf,rev);
            int i=0;
            for(JsonNode n:order)exec(c,"INSERT INTO run_nodes(run_id,node_id,ordinal,node_type,status,node_name) VALUES(?,?,?,?,'pending',?)",
                run,id(n,"id"),i++,id(n,"type"),id(n,"name"));
            event(c,run,"run.queued",null,null,J.obj("reason","submitted"));
    }
    JsonNode list(Map<String,String> q){
        int size=limit(q.get("limit"),20,50);var mark=position(q.get("cursor"),2);String wf=optionalId(q,"workflowId");
        return db.read(c->{
            var query=new Logs.Query("SELECT r.* FROM runs r WHERE (r.created_ms,r.id)<(?,?) AND (? IS NULL OR r.workflow_id=?)");
            Collections.addAll(query.args,mark==null?Long.MAX_VALUE:mark.get(0).asLong(),mark==null?"":mark.get(1).asText(),wf,wf);
            TeamAccess.filter(query,"workflows","r.workflow_id");
            TeamEvidence.filter(c,query,false);
            query.add(" ORDER BY r.created_ms DESC,r.id DESC LIMIT ?",size+1);
            var rows=query.fetch(c);
            String next=null;if(rows.size()>size){rows.remove(size);var r=rows.get(size-1);next=cursor(r.get("created_ms"),r.get("id"));}
            var items=J.arr();rows.forEach(r->items.add(summary(r)));return J.obj("items",items,"nextCursor",next);
        });
    }
    private static Map<String,JsonNode> nodeMap(JsonNode graph){
        Map<String,JsonNode> byId=new HashMap<>();for(var n:graph.path("nodes"))byId.put(id(n,"id"),n);return byId;
    }
    JsonNode snapshot(String run){
        return db.read(c->{
            var h=head(c,run);JsonNode graph=decoded(h,"graph_json");var map=nodeMap(graph);
            var nodes=J.arr();
            for(var r:all(c,"SELECT n.node_id,n.status,n.note,n.error_json,"+DEGRADED+" FROM run_nodes n WHERE n.run_id=? ORDER BY n.ordinal",run))
                nodes.add(nodeSummary(r,map.get(id(r,"node_id"))));
            var edges=J.arr();for(var r:all(c,"SELECT edge_id FROM taken_edges WHERE run_id=? ORDER BY rowid",run))edges.add(r.get("edge_id"));
            var a=one(c,"SELECT * FROM approvals WHERE run_id=? AND status='pending'",run);
            var b=one(c,"""
                SELECT t.edge_id,t.from_node,t.to_node,n.output_json FROM runs r JOIN run_events e ON e.run_id=r.id AND e.seq=r.last_seq
                JOIN taken_edges t ON t.run_id=r.id AND t.edge_id=e.edge_id JOIN run_nodes n ON n.run_id=r.id AND n.node_id=t.from_node
                WHERE r.id=? AND r.status='running' AND e.kind='edge.breakpoint_hit'
                """,run);
            var result=J.obj("run",summary(h),"graph",graph,"input",h.get("input_text"),"nodes",nodes,"takenEdges",edges,
                "pendingApproval",a==null?null:approval(a),"pendingBreakpoint",b==null?null:J.obj("edgeId",b.get("edge_id"),"from",b.get("from_node"),"to",b.get("to_node"),"payload",decoded(b,"output_json")),
                "outputs",h.hasNonNull("outputs_json")?decoded(h,"outputs_json"):J.arr(),"error",decoded(h,"error_json"));
            if(h.hasNonNull("workflow_id"))result.put("workflowAvailable",one(c,"SELECT 1 FROM workflows WHERE id=? AND deleted_ms IS NULL",id(h,"workflow_id"))!=null);
            return result;
        });
    }
    static JsonNode receipt(JsonNode r){
        return J.obj("attemptId",r.get("attempt_id"),"status",r.get("status"),"providerLabel",r.get("provider_label"),"serviceTier",r.get("service_tier"),
            "responseText",r.get("response_text"),"requestedModel",r.get("requested_model"),"returnedModel",r.get("returned_model"),"completionId",r.get("completion_id"),
            "providerRequestId",r.get("provider_request_id"),"finishReason",r.get("finish_reason"),"usage",decoded(r,"usage_json"),"httpStatus",r.get("http_status"),
            "request",decoded(r,"request_json"),"intentAt",Checks.stamp(r,"intent_ms"),"finishedAt",Checks.stamp(r,"finished_ms"),
            "durationMs",r.hasNonNull("finished_ms")?Math.max(0,r.path("finished_ms").asLong()-r.path("intent_ms").asLong()):null);
    }
    JsonNode detail(String run,String node){
        return db.read(c->{
            var h=head(c,run);var n=nodeMap(decoded(h,"graph_json")).get(node);if(n==null)throw nodeMissing();
            var row=one(c,"SELECT n.*,"+DEGRADED+" FROM run_nodes n WHERE n.run_id=? AND n.node_id=?",run,node);
            var call=one(c,"SELECT * FROM model_calls WHERE run_id=? AND node_id=?",run,node);
            var result=J.obj("node",nodeSummary(row,n),"input",decoded(row,"input_json"),"output",decoded(row,"output_json"),"modelCall",call==null?null:receipt(call));
            var decision=one(c,"SELECT payload_json FROM run_events WHERE run_id=? AND node_id=? AND kind='route.decided' ORDER BY seq DESC LIMIT 1",run,node);
            if(decision!=null)result.set("routing",decoded(decision,"payload_json"));
            if(n.path("config").has("origin"))result.set("origin",n.path("config").get("origin"));
            if(n.path("config").has("mcpTools")){
                var events=J.arr();
                for(var e:all(c,"SELECT * FROM run_events WHERE run_id=? AND node_id=? AND (kind LIKE 'mcp.%' OR kind='model.continued') ORDER BY seq",run,node))
                    events.add(J.obj("seq",e.get("seq"),"kind",e.get("kind"),"at",Checks.stamp(e,"at_ms"),"data",decoded(e,"payload_json")));
                result.set("toolEvents",events);
            }
            if("human".equals(id(n,"type"))){var a=one(c,"SELECT * FROM approvals WHERE run_id=? AND node_id=?",run,node);if(a!=null)result.set("approval",approval(a));}
            return result;
        });
    }
}

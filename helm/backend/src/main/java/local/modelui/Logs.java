package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.*;
import java.sql.*;
import java.util.*;
import static local.modelui.Checks.*;
import static local.modelui.Db.*;

final class Logs {
    final Db db;
    Logs(Db db){this.db=db;}
    static final String VISITED="n.status NOT IN ('pending','skipped')";
    static final String STATE="CASE WHEN n.status='pending' AND r.terminal_ms IS NOT NULL THEN 'unreached' ELSE n.status END";
    static final String NODE_TIME="coalesce(n.started_ms,n.ended_ms,r.created_ms)";
    static final Set<String> NODE_STATES=Set.of("pending","running","waiting_approval","succeeded","failed","skipped","cancelled","unreached");
    static final Set<String> RUN_STATES=Set.of("queued","running","waiting_approval","succeeded","failed","cancelled");
    static class Query {
        final StringBuilder sql=new StringBuilder();final List<Object> args=new ArrayList<>();
        Query(String start){sql.append(start);}
        void add(String text,Object... values){sql.append(text);Collections.addAll(args,values);}
        void filter(String column,Object value){if(value!=null)add(" AND "+column+"=?",value);}
        void nodeMatch(){
            add("(log_text(n.node_id,n.node_name,n.note) OR log_doc(n.input_json,n.output_json,n.error_json)"
                +" OR EXISTS (SELECT 1 FROM run_events e WHERE e.run_id=n.run_id AND e.node_id=n.node_id"
                +" AND e.kind LIKE 'mcp.%' AND log_doc(e.payload_json)))");
        }
        void dateRange(Map<String,String> q,String column){
            Long from=number(q.get("from")),to=number(q.get("to"));
            if(from!=null&&to!=null&&from>=to)throw ApiError.invalid("日期范围无效。");
            if(from!=null)add(" AND "+column+">=?",from);if(to!=null)add(" AND "+column+"<?",to);
        }
        ArrayNode fetch(Connection c)throws SQLException{return all(c,sql.toString(),args.toArray());}
    }
    static ObjectNode requestSummary(JsonNode r,long at){
        var out=Runs.summary(r);long end=r.hasNonNull("terminal_ms")?r.get("terminal_ms").asLong():at;
        out.put("durationMs",Math.max(0,end-r.path("created_ms").asLong()));
        out.put("endedAt",Checks.stamp(r,"terminal_ms"));out.put("workflowDeleted",r.hasNonNull("workflow_deleted_ms"));return out;
    }
    static void nodeFilter(Map<String,String> q,Query s){
        String kind=q.get("nodeType"),state=q.get("state");
        if(kind!=null&&!GraphOps.catalog().path("types").has(kind))throw ApiError.invalid("节点类型无效。");
        if(state!=null&&!NODE_STATES.contains(state))throw ApiError.invalid("节点状态无效。");
        s.filter("n.node_type",kind);s.filter(STATE,state);
    }
    JsonNode requests(Map<String,String> q){
        return db.read(c->RequestIndex.query(c,q));
    }
    static Long duration(JsonNode r,String state,long at){
        if(!r.hasNonNull("started_ms"))return null;
        if(!r.hasNonNull("ended_ms")&&!Set.of("running","waiting_approval").contains(state))return null;
        long end=r.hasNonNull("ended_ms")?r.path("ended_ms").asLong():at;
        return Math.max(0,end-r.path("started_ms").asLong());
    }
    JsonNode trace(String id,Map<String,String> q){
        known(q,"q","nodeType","state");String term=keyword(q.get("q"));
        Query s=new Query("SELECT n.*,"+Runs.DEGRADED+","+STATE+" AS state,"+VISITED+" AS visited, (SELECT min(e.seq) FROM run_events e WHERE e.run_id=n.run_id AND e.node_id=n.node_id AND e.kind IN('node.started','node.failed','node.succeeded','node.cancelled')) AS first_seq,(1");
        if(!term.isEmpty()&&!db.engine().equals("mysql")){s.add(" AND ");s.nodeMatch();}nodeFilter(q,s);
        s.add(") IS TRUE AS matches FROM run_nodes n JOIN runs r ON r.id=n.run_id WHERE r.id=? ORDER BY visited DESC,first_seq IS NULL,first_seq,coalesce(n.started_ms,n.ended_ms),n.ordinal",id);
        return db.read(c->{
            if(!term.isEmpty())RequestIndex.install(c,term);
            var h=one(c,"SELECT r.*,w.deleted_ms AS workflow_deleted_ms,w.name AS live_name,w.revision AS live_revision,"+RequestIndex.diagnostics()+" FROM runs r LEFT JOIN workflows w ON w.id=r.workflow_id WHERE r.id=?",id);
            if(h==null)throw Runs.missing();long at=now();var nodes=J.arr();
            var candidates=s.fetch(c);
            if(!term.isEmpty()&&Db.mysql(c))new MySqlLogSearch(c,term).markNodes(candidates,false);
            for(var r:candidates)nodes.add(J.obj("nodeId",r.get("node_id"),"name",r.get("node_name"),"type",r.get("node_type"),"state",r.get("state"),"visited",r.path("visited").asInt()!=0,"matches",r.path("matches").asInt()!=0,
                "degraded",r.path("degraded").asInt()!=0,"note",r.get("note"),"startedAt",Checks.stamp(r,"started_ms"),"endedAt",Checks.stamp(r,"ended_ms"),"durationMs",duration(r,id(r,"state"),at)));
            var summary=requestSummary(h,at);
            for(var item:candidates){
                if("api".equals(id(item,"node_type"))&&item.hasNonNull("output_json")
                        &&HttpAssetsCall.exampleOrder(decoded(item,"output_json").path("apiCall"))){
                    summary.put("exampleOrder",true);
                    break;
                }
            }
            if(h.hasNonNull("live_revision")&&!h.hasNonNull("workflow_deleted_ms"))
                summary.set("currentWorkflow",J.obj("name",h.get("live_name"),"revision",h.get("live_revision")));
            var owner=one(c,"SELECT agent_id,'online' AS source FROM quality_requests WHERE id=? UNION ALL "+
                "SELECT s.agent_id,'debug' FROM agent_turns t JOIN agent_sessions s ON s.id=t.session_id WHERE t.run_id=? LIMIT 1",id,id);
            if(owner!=null){summary.set("agentId",owner.get("agent_id"));summary.set("trafficSource",owner.get("source"));}
            if("running".equals(h.path("status").asText())){
                var pause=one(c,"SELECT edge_id,payload_json FROM run_events WHERE run_id=? AND seq=? AND kind='edge.breakpoint_hit'",id,h.path("last_seq").asLong());
                if(pause!=null){
                    var edge=decoded(pause,"payload_json");
                    summary.set("pendingBreakpoint",J.obj("edgeId",pause.get("edge_id"),"from",edge.get("from"),"to",edge.get("to")));
                }
            }
            RequestIndex.decorate(c,summary,h);
            return J.obj("request",summary,"input",h.get("input_text"),"outputs",decoded(h,"outputs_json"),"error",decoded(h,"error_json"),"nodes",nodes);
        });
    }
    JsonNode nodes(Map<String,String> q){
        known(q,"workflowId","runId","nodeId","nodeType","state","q","from","to","limit","cursor");
        int size=limit(q.get("limit"),30,100);String term=keyword(q.get("q"));
        Query s=new Query("""
           SELECT r.id AS rid,r.name,r.status AS run_status,r.created_ms,r.workflow_id,r.workflow_revision,
             w.deleted_ms AS deleted,w.name AS current_name,n.*,json_extract(n.error_json,'$.code') AS error_code,json_extract(n.error_json,'$.message') AS error_message,
           """+Runs.DEGRADED+","+STATE+" AS state FROM runs r JOIN run_nodes n ON n.run_id=r.id LEFT JOIN workflows w ON w.id=r.workflow_id WHERE 1=1");
        TeamAccess.filter(s,"workflows","r.workflow_id");
        s.filter("r.workflow_id",optionalId(q,"workflowId"));s.filter("r.id",optionalId(q,"runId"));s.filter("n.node_id",q.get("nodeId"));nodeFilter(q,s);s.dateRange(q,NODE_TIME);
        boolean mysqlSearch=db.engine().equals("mysql")&&!term.isEmpty();
        if(!term.isEmpty()&&!mysqlSearch){s.add(" AND (log_text(r.name,w.name,r.id) OR ");s.nodeMatch();s.add(")");}
        var pos=position(q.get("cursor"),3);
        if(pos!=null){long ord=pos.get(2).asLong();if(ord<0)throw ApiError.invalid("节点游标无效。");s.add(" AND (r.created_ms,r.id,-n.ordinal)<(?,?,?)",pos.get(0).asLong(),pos.get(1).asText(),-ord);}

        return db.read(c->{
            if(!term.isEmpty())RequestIndex.install(c,term);
            TeamEvidence.filter(c,s,false);
            if(!mysqlSearch)s.add(" ORDER BY r.created_ms DESC,r.id DESC,n.ordinal ASC LIMIT ?",size+1);
            var rows=mysqlSearch?new MySqlLogSearch(c,term).pageNodes(s,size+1):s.fetch(c);String next=null;if(rows.size()>size){rows.remove(size);var e=rows.get(size-1);next=cursor(e.get("created_ms"),e.get("rid"),e.get("ordinal"));}
            var items=J.arr();long at=now();
            for(var r:rows)items.add(J.obj("workflowId",r.get("workflow_id"),"workflowRevision",r.get("workflow_revision"),"workflowName",r.get("name"),"workflowCurrentName",r.get("current_name"),"workflowDeleted",r.hasNonNull("deleted"),
                "runId",r.get("rid"),"runStatus",r.get("run_status"),"runCreatedAt",Checks.stamp(r,"created_ms"),"nodeId",r.get("node_id"),"nodeName",r.get("node_name"),"nodeType",r.get("node_type"),"ordinal",r.get("ordinal"),"state",r.get("state"),
                "startedAt",Checks.stamp(r,"started_ms"),"endedAt",Checks.stamp(r,"ended_ms"),"durationMs",duration(r,id(r,"state"),at),"degraded",r.path("degraded").asInt()!=0,"note",r.get("note"),"errorCode",r.get("error_code"),"errorMessage",r.get("error_message")));
            return J.obj("items",items,"nextCursor",next);
        });
    }
    JsonNode timeline(String run,Map<String,String> q){
        known(q,"after","limit","nodeId");int size=limit(q.get("limit"),30,100);long after=q.containsKey("after")?number(q.get("after")):0;String node=q.get("nodeId");
        if(after<0)throw ApiError.invalid("事件游标须为非负整数。");
        return db.read(c->{
            var h=Runs.head(c,run);if(after>h.path("last_seq").asLong())throw ahead();
            if(node!=null&&one(c,"SELECT 1 FROM run_nodes WHERE run_id=? AND node_id=?",run,node)==null)throw Runs.nodeMissing();
            var rows=all(c,"""
               SELECT e.*,n.node_name,t.from_node,t.to_node,t.port FROM run_events e
               LEFT JOIN run_nodes n ON n.run_id=e.run_id AND n.node_id=e.node_id LEFT JOIN taken_edges t ON t.run_id=e.run_id AND t.edge_id=e.edge_id
               WHERE e.run_id=? AND e.seq>? AND (? IS NULL OR e.node_id=? OR t.from_node=? OR t.to_node=?) ORDER BY e.seq LIMIT ?
               """,run,after,node,node,node,node,size+1);
            Long next=null;if(rows.size()>size){rows.remove(size);next=rows.get(size-1).path("seq").asLong();}
            var items=J.arr();for(var r:rows)items.add(J.obj("seq",r.get("seq"),"kind",r.get("kind"),"at",Checks.stamp(r,"at_ms"),"nodeId",r.get("node_id"),"nodeName",r.get("node_name"),
                "edgeId",r.get("edge_id"),"fromNode",r.get("from_node"),"toNode",r.get("to_node"),"port",r.get("port"),"data",decoded(r,"payload_json")));
            return J.obj("runId",run,"status",h.get("status"),"lastSeq",h.get("last_seq"),"items",items,"nextAfter",next);
        });
    }
    static ApiError ahead(){return new ApiError(409,"CURSOR_AHEAD","游标大于运行已提交的事件序号。");}
}

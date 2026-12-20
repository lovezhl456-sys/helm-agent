package local.modelui.quality.runtime;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.HashMap;
import java.util.Map;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.integration.http.HttpAssetsCall;
import local.modelui.persistence.Db;
import local.modelui.persistence.RunState;

import static local.modelui.quality.data.QualityStore.list;
import static local.modelui.quality.data.QualityStore.require;

/** 请求列表、巡检、归因和历史回放共用同一份步骤及调用证据。 */
public final class RequestEvidence {
    private RequestEvidence() {}

    public static ObjectNode detail(Connection c,String run)throws SQLException{
        var r=require(c,"requests",run);
        var frozen=require(c,"releases",r.path("releaseId").asText());
        var graph=frozen.path("graph");
        var steps=r.hasNonNull("terminalMs")?list(c,"steps",null,run):steps(c,r,RunState.head(c,run));
        var calls=list(c,"calls",null,run);
        var edges=J.arr();
        for(var s:steps)for(var e:s.path("edgeIds"))edges.add(e);
        var exposure=Db.one(c,"SELECT doc FROM quality_exposures WHERE id=? OR json_extract(doc,'$.runId')=? LIMIT 1",run,run);
        var gaps=J.arr();
        if(Db.one(c,"SELECT 1 FROM runs WHERE id=?",run)==null)gaps.add("运行已过保存期，展示归档证据");
        r.put("archived",!gaps.isEmpty()).put("runAvailable",gaps.isEmpty());
        boolean expired=r.path("contentExpired").asBoolean();
        if(expired)gaps.add("请求原文与调用内容已到期清除，保留步骤、编号和状态供核对。");
        if(r.hasNonNull("terminalMs")&&steps.isEmpty())gaps.add("无已归档的步骤");
        for(var call:calls){
            if("api".equals(call.path("type").asText())&&HttpAssetsCall.exampleOrder(call.path("result")))
                r.put("exampleOrder",true);
            if("unknown".equals(call.path("status").asText()))gaps.add(call.path("nodeId").asText()+" · 结果未知");
            else if(!expired&&call.path("selectedAttempt").asBoolean()&&!call.hasNonNull("result"))gaps.add(call.path("nodeId").asText()+" · 采用结果缺失");
        }
        return J.obj("request",r,"assignment",r.get("assignment"),"exposure",exposure==null?null:Checks.decoded(exposure,"doc"),
            "graph",graph,"graphRef",J.obj("releaseId",r.get("releaseId"),"workflowId",r.get("workflowId"),"revision",r.get("workflowRevision"),"sources",frozen.path("manifest").get("sources"),"available",r.get("runAvailable")),"steps",steps,"nodes",steps,"edges",edges,"takenEdges",edges,"calls",calls,"gaps",gaps,"nextCursor",null);
    }

    public static ArrayNode steps(Connection c,ObjectNode request,ObjectNode h)throws SQLException{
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

    public static String path(JsonNode n){
        var origin=n.path("config").path("origin");
        return (origin.hasNonNull("workflowId")?origin.path("workflowId").asText()+"/":"")+n.path("id").asText();
    }
}

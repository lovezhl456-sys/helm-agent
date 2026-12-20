package local.modelui.resources;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import local.modelui.access.TeamAccess;
import local.modelui.core.J;
import local.modelui.quality.references.KnowledgeReferences;

import static local.modelui.core.Checks.decoded;
import static local.modelui.core.Checks.id;
import static local.modelui.persistence.Db.all;

/** 只读解析草稿、已固定的编排副本和实际在用版本。不能用最新草稿替代发布时的依赖。 */
final class ResourceReferences {
    private final String kind,target,defaultModel;
    private final List<ObjectNode> visible=new ArrayList<>();
    private final Map<String,List<Parent>> parents=new HashMap<>();
    private boolean restricted=false,incomplete=false;
    private final Set<String> seen=new HashSet<>();
    private record Graph(String workflow,long revision,String title,String agent,String agentName,String lane,String release){}
    private record Parent(Graph graph,String slot){}
    private record Match(String version,String tool,boolean backup){
        Match(String version,String tool){this(version,tool,false);}
    }
    ResourceReferences(String kind,String target,String defaultModel){
        this.kind=kind;this.target=target;this.defaultModel=defaultModel;
    }
    ObjectNode read(Connection c,int page)throws SQLException{
        var hits=new ArrayList<Runnable>();
        String token=kind.equals("models")?"llm":target;
        for(var row:all(c,"""
            SELECT w.id,w.revision,w.name,w.graph_json,a.id AS agent_id,json_extract(a.config,'$.name') AS agent_name
            FROM workflows w LEFT JOIN agents a ON a.workflow_id=w.id
            WHERE w.deleted_ms IS NULL AND (instr(w.graph_json,?)>0 OR instr(w.graph_json,'flowSlot')>0)
            ORDER BY w.id
            """,token)){
            Graph graph=new Graph(id(row,"id"),row.path("revision").asLong(),id(row,"name"),id(row,"agent_id"),id(row,"agent_name"),"draft",null);
            var draft=decoded(row,"graph_json");
            for(var node:draft.path("nodes")){
                var cfg=node.path("config");
                if("flowSlot".equals(id(node,"type"))&&cfg.hasNonNull("workflowId"))
                    parents.computeIfAbsent(id(cfg,"workflowId"),x->new ArrayList<>()).add(new Parent(graph,id(node,"id")));
                for(var hit:match(node,J.obj()))hits.add(()->add(graph,node,hit,new ArrayList<>(),new HashSet<>()));
            }
        }
        for(var hit:hits)hit.run();
        // 正在放量时并列 A 和 B。已全量后同时核对即时回退基线。
        for(var row:all(c,"""
            WITH serving(agent_id,release_id,lane) AS (
              SELECT agent_id,json_extract(doc,'$.stableReleaseId'),'stable' FROM quality_bindings
              UNION
              SELECT b.agent_id, CASE e.state WHEN 'completed' THEN json_extract(e.doc,'$.baselineReleaseId')
                ELSE json_extract(e.doc,'$.candidateReleaseId') END,
                CASE e.state WHEN 'completed' THEN 'rollback' ELSE 'experiment' END
              FROM quality_bindings b JOIN quality_experiments e
                ON e.id=json_extract(b.doc,'$.experimentId') AND e.agent_id=b.agent_id
              WHERE e.state IN ('created','active','completed')
            )
            SELECT s.agent_id,s.lane,s.release_id,r.doc FROM serving s LEFT JOIN quality_releases r
              ON r.agent_id=s.agent_id AND r.id=s.release_id ORDER BY s.agent_id,s.lane,s.release_id
            """)){
            if(!row.hasNonNull("doc")){incomplete=true;continue;}
            var d=decoded(row,"doc");
            var graph=new Graph(id(d,"workflowId"),d.path("workflowRevision").asLong(),d.path("graph").path("name").asText(),
                id(row,"agent_id"),d.path("config").path("name").asText(),id(row,"lane"),id(row,"release_id"));
            for(var node:d.path("graph").path("nodes"))for(var hit:match(node,d.path("profile")))
                add(graph,node,hit,new ArrayList<>(),new HashSet<>());
        }
        int size=50,pages=(visible.size()+size-1)/size;
        int current=Math.min(page,Math.max(1,pages)),start=(current-1)*size;
        return J.obj("items",visible.subList(start,Math.min(start+size,visible.size())),"page",current,"pages",pages,
            "visibleTotal",visible.size(),"restricted",restricted,"incomplete",incomplete,
            "fingerprint",J.hash(J.arr(TeamAccess.scope(),visible,restricted,incomplete)));
    }
    private List<Match> match(JsonNode node,JsonNode profile){
        var cfg=node.path("config");
        switch(kind){
            case "functions" -> {
                if(target.equals(id(cfg,"functionId")))return List.of(new Match(id(cfg,"functionVersion"),null));
            }
            case "apis" -> {
                if(target.equals(id(cfg,"apiId")))return List.of(new Match(id(cfg,"apiRevision"),null));
            }
            case "knowledge" -> {
                if(KnowledgeReferences.uses(cfg,target))return List.of(new Match(null,null));
            }
            case "mcp" -> {
                var matches=new ArrayList<Match>();
                for(var ref:cfg.path("mcpTools")){
                    String value=ref.asText();
                    if(value.startsWith(target+"/"))matches.add(new Match(profile.path("mcpRevisions").path(target).asText(null),value.substring(target.length()+1)));
                }
                return matches;
            }
            case "models" -> {
                if(!"llm".equals(id(node,"type")))return List.of();
                var pinned=profile.path("nodes").path(id(node,"id"));
                String key=pinned.path("id").asText(cfg.path("modelId").asText(defaultModel));
                if(key==null)incomplete=true;
                if(target.equals(key))return List.of(new Match(id(pinned,"fingerprint"),null));
                // 草稿读取节点设置。已发布版本只承认当时实际冻结的备用绑定。
                var backup=pinned.path("backup");
                String backupId=profile.isEmpty()?id(cfg,"backupModelId"):id(backup,"id");
                if(target.equals(backupId))return List.of(new Match(id(backup,"fingerprint"),null,true));
            }
        }
        return List.of();
    }
    private void add(Graph g,JsonNode node,Match hit,List<String> slots,Set<String> chain){
        if(slots.size()>=32||visible.size()>=50_000||!chain.add(g.workflow)){incomplete=true;return;}
        var origin=node.path("config").path("origin");
        String source=origin.path("workflowId").asText(g.workflow);
        if(!TeamAccess.allowed("view","workflows",g.workflow)||!TeamAccess.allowed("view","workflows",source)
            ||g.agent!=null&&!TeamAccess.allowed("view","agents",g.agent)){
            restricted=true;return;
        }
        String key=g.workflow+"/"+g.lane+"/"+slots+"/"+id(node,"id")+"/"+hit.tool;
        if(!seen.add(key))return;
        var ref=J.obj("workflowId",g.workflow,"workflowRevision",g.revision,"workflowName",g.title,
            "agentId",g.agent,"agentName",g.agentName,"lane",g.lane,"releaseId",g.release,
            "nodeId",slots.isEmpty()?id(node,"id"):slots.get(0),"nodeName",id(node,"name"),
            "indirect",!slots.isEmpty()||origin.isObject(),"slots",slots,"origin",origin.isObject()?origin:null,
            "version",hit.version,"tool",hit.tool);
        if(hit.backup)ref.put("modelRole","backup");
        visible.add(ref);
        if(g.release!=null)return;
        for(var parent:parents.getOrDefault(g.workflow,List.of())){
            var path=new ArrayList<>(slots);path.add(0,parent.slot);
            add(parent.graph,node,hit,path,new HashSet<>(chain));
        }
    }
}

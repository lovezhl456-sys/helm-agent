package local.modelui.access;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Set;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import local.modelui.persistence.SqlQuery;

import static local.modelui.persistence.Db.one;

/** 按当时的图和发布快照校验引用，避免通过历史日志、调试会话和模型上下文绕过资源权限。 */
public final class TeamEvidence {
    private static final Set<String> PRIVATE=Set.of("arguments","raw","responseBody","requestBody","modelRequest",
            "modelResponse","sessionWrites","sessionVariables","headers","requestHeaders","responseHeaders");
    private TeamEvidence(){}
    private static boolean limited(){
        if(TeamAccess.current()==null)return false;
        for(String type:TeamAccess.KINDS)if(TeamAccess.visibleIds(type)!=null)return true;
        return false;
    }
    public static void checkAgent(Connection c,String agent,boolean history)throws SQLException{
        if(!limited())return;
        var data=one(c,"SELECT w.graph_json FROM agents a JOIN workflows w ON a.workflow_id=w.id WHERE a.id=?",agent);
        if(data!=null)TeamAccess.graph(Checks.decoded(data,"graph_json"));
        if(history){
            try(var ps=Db.statement(c,"SELECT doc FROM quality_releases WHERE agent_id=?",agent);var rows=ps.executeQuery()){
                while(rows.next()){
                    var release=J.parse(rows.getString(1));
                    checkSnapshot(release.path("graph"),release.path("profile"));
                }
            }
        }
    }
    public static void checkSession(Connection c,String session)throws SQLException{
        if(!limited())return;
        try(var ps=Db.statement(c,"SELECT r.graph_json,r.model_profile_json FROM agent_turns t JOIN runs r ON r.id=t.run_id WHERE t.session_id=?",session);var rows=ps.executeQuery()){
            while(rows.next())checkSnapshot(J.parse(rows.getString(1)),J.parse(rows.getString(2)));
        }
    }
    static void checkRun(Connection c,String run,String action)throws SQLException{
        if(!limited())return;
        var row=one(c,"""
            SELECT r.workflow_id,r.graph_json,r.model_profile_json,coalesce(q.agent_id,s.agent_id) AS owner
            FROM runs r LEFT JOIN quality_requests q ON q.id=r.id LEFT JOIN agent_turns t ON t.run_id=r.id
            LEFT JOIN agent_sessions s ON s.id=t.session_id WHERE r.id=?
            """,run);
        if(row==null)throw TeamAccess.denied();
        TeamAccess.require(action,"workflows",row.path("workflow_id").asText(null));
        if(row.hasNonNull("owner"))TeamAccess.require(action,"agents",row.path("owner").asText());
        checkSnapshot(Checks.decoded(row,"graph_json"),Checks.decoded(row,"model_profile_json"));
    }
    private static void checkSnapshot(JsonNode graph, JsonNode profile){
        if (!visible(graph,profile)) throw TeamAccess.denied();
    }
    /** 先限制可见集合，再做关键词和分页。隐藏的工具值和受限库内容均不能通过命中计数旁证。 */
    public static void filter(Connection c,SqlQuery query,boolean archives)throws SQLException{
        if(!limited())return;
        Set<String> denied=new HashSet<>(),releases=new HashSet<>();
        var candidates=new SqlQuery("""
            SELECT r.id,r.graph_json,COALESCE(q.agent_id,s.agent_id) AS owner,r.model_profile_json FROM runs r
            LEFT JOIN quality_requests q ON q.id=r.id
            LEFT JOIN agent_turns t ON t.run_id=r.id LEFT JOIN agent_sessions s ON s.id=t.session_id WHERE 1=1
            """);
        TeamAccess.filter(candidates,"workflows","r.workflow_id");
        try(var ps=Db.statement(c,candidates.sql(),candidates.parameters());var rows=ps.executeQuery()){
            while(rows.next()){
                String owner=rows.getString(3);
                if(owner!=null&&!TeamAccess.allowed("view","agents",owner)
                        ||!visible(J.parse(rows.getString(2)),J.parse(rows.getString(4))))denied.add(rows.getString(1));
            }
        }
        if(archives){
            var published=new SqlQuery("SELECT id,doc FROM quality_releases WHERE 1=1");
            TeamAccess.filter(published,"agents","agent_id");
            try(var ps=Db.statement(c,published.sql(),published.parameters());var rows=ps.executeQuery()){
                while(rows.next())if(!visibleRelease(J.parse(rows.getString(2))))releases.add(rows.getString(1));
            }
            if(!releases.isEmpty())query.add(" AND (r.release_id IS NULL OR r.release_id NOT IN (SELECT value FROM json_each(?)))",J.json(releases));
            if(!denied.isEmpty())query.add(" AND (r.original_id IS NULL OR r.original_id NOT IN (SELECT value FROM json_each(?)))",J.json(denied));
        }
        if(!denied.isEmpty())query.add(" AND r.id NOT IN (SELECT value FROM json_each(?))",J.json(denied));
    }
    /** 流式检索只复核待比对的小批候选。历史原图与发布图都要有权查看。 */
    public static void restrict(Connection c,ArrayNode candidates)throws SQLException{
        if(!limited()||candidates.isEmpty())return;
        Set<String> runs=new HashSet<>(),releases=new HashSet<>(),denied=new HashSet<>();
        for(var row:candidates){
            if(!row.path("archived").asBoolean()&&!row.hasNonNull("batch_id"))runs.add(row.path("id").asText());
            if(row.hasNonNull("original_id"))runs.add(row.path("original_id").asText());
            if(row.hasNonNull("release_id"))releases.add(row.path("release_id").asText());
        }
        // 回归也会检索基线侧。两侧发布图都通过授权，才能显示这个样本。
        var batches=new HashSet<String>();
        var sides=new HashMap<String,Set<String>>();
        for(var row:candidates)if(row.hasNonNull("batch_id")){
            batches.add(row.path("batch_id").asText());
            sides.put(row.path("id").asText(),new HashSet<>());
        }
        if(!batches.isEmpty()){
            String ids=String.join(",",Collections.nCopies(batches.size(),"?"));
            for(var raw:Db.all(c,"SELECT case_id,release_id FROM quality_cases WHERE parent_id IN ("+ids+")",batches.toArray())){
                var side=sides.get(raw.path("case_id").asText());
                if(side==null)continue;
                String release=raw.path("release_id").asText("");
                side.add(release);releases.add(release);
            }
        }
        if(!runs.isEmpty()){
            String args=String.join(",",Collections.nCopies(runs.size(),"?"));
            try(var ps=Db.statement(c,"""
                    SELECT r.id,r.graph_json,r.workflow_id,COALESCE(q.agent_id,s.agent_id),r.model_profile_json
                    FROM runs r LEFT JOIN quality_requests q ON q.id=r.id
                    LEFT JOIN agent_turns t ON t.run_id=r.id LEFT JOIN agent_sessions s ON s.id=t.session_id
                    WHERE r.id IN (
                    """+args+")",runs.toArray());var rows=ps.executeQuery()){
                while(rows.next()){
                    String owner=rows.getString(4);
                    if(owner!=null&&!TeamAccess.allowed("view","agents",owner)
                            ||!TeamAccess.allowed("view","workflows",rows.getString(3))
                            ||!visible(J.parse(rows.getString(2)),J.parse(rows.getString(5))))denied.add(rows.getString(1));
                }
            }
        }
        if(!releases.isEmpty()){
            String args=String.join(",",Collections.nCopies(releases.size(),"?"));
            try(var ps=Db.statement(c,"SELECT id,agent_id,doc FROM quality_releases WHERE id IN ("+args+")",releases.toArray());
                var rows=ps.executeQuery()){
                while(rows.next())if(TeamAccess.allowed("view","agents",rows.getString(2))
                    &&visibleRelease(J.parse(rows.getString(3))))releases.remove(rows.getString(1));
            }
        }
        for(int i=candidates.size()-1;i>=0;i--){
            var row=candidates.get(i);
            var side=sides.get(row.path("id").asText());
            if(side!=null&&!Collections.disjoint(side,releases)||denied.contains(row.path("id").asText())||denied.contains(row.path("original_id").asText())
                    ||releases.contains(row.path("release_id").asText()))candidates.remove(i);
        }
    }
    private static boolean visibleRelease(JsonNode release){
        return visible(release.path("graph"),release.path("profile"));
    }
    private static boolean visible(JsonNode graph,JsonNode profile){
        var reader=TeamAccess.current();
        if (reader==null) return true;
        if (!TeamAccess.canReadGraph(reader,graph)) return false;
        // 旧记录按图上显式引用授权。启用了保护的节点还需覆盖冻结的默认主模型和备用模型。
        for (var binding : profile.path("nodes")) {
            if ((binding.has("toolCallMode") || binding.has("toolPolicy") || binding.has("backup"))
                    && !TeamAccess.canReadModel(reader,binding)) return false;
        }
        return true;
    }
    public static JsonNode display(JsonNode data){
        return display(data,TeamAccess.masked());
    }
    public static JsonNode display(JsonNode data,boolean restricted){
        JsonNode safe=QualityEvidencePolicy.view(data);
        if(restricted)remove(safe);
        return safe;
    }
    private static void remove(JsonNode n){
        if(n instanceof ObjectNode row)row.remove(PRIVATE);
        if(n!=null&&n.isContainerNode())n.forEach(TeamEvidence::remove);
    }
}

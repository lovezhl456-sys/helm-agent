package local.modelui.access;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.HashMap;
import java.util.Map;
import java.util.Set;
import java.util.StringJoiner;
import java.util.TreeSet;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.persistence.SqlQuery;
import local.modelui.quality.data.QualityStore;

import static local.modelui.persistence.Db.all;
import static local.modelui.persistence.Db.one;

/** 由服务端认证的请求上下文。后台任务不继承人类会话。 */
public final class TeamAccess {
    static final Set<String> ACTIONS=Set.of("view","edit","debug","review","apply","register","publishKnowledge","approve","withdraw","stop","manage","evidence");
    public static final Set<String> KINDS=Set.of("agents","workflows","knowledge","functions","apis","mcp","models");
    private static final ThreadLocal<Principal> USER=new ThreadLocal<>();
    public record Principal(String id,String name,long revision,String workspace,Set<String> actions,Map<String,Set<String>> resources){
        public boolean has(String action){return actions.contains(action);}
        public boolean can(String action,String kind,String id){
            if(!has(action))return false;
            if(kind==null)return true;
            Set<String> keys=resources.getOrDefault(kind,Set.of());
            return keys.contains("*")||id!=null&&keys.contains(id);
        }
        Set<String> ids(String kind){
            if(!has("view"))return Set.of();
            var ids=resources.getOrDefault(kind,Set.of());
            return ids.contains("*")?null:ids;
        }
        ObjectNode publicView(){
            return J.obj("id",id,"name",name,"revision",revision,"workspace",workspace,"actions",actions,"resources",resources);
        }
    }
    public static Principal principal(Connection c,JsonNode row,String workspace)throws SQLException{
        var kinds=new HashMap<String,Set<String>>();
        var actions=new TreeSet<String>();
        for(JsonNode a:Checks.decoded(row,"actions"))actions.add(a.asText());
        var ids=Checks.decoded(row,"resources");
        for(String kind:KINDS){
            var selected=new TreeSet<String>();
            for(JsonNode id:ids.path(kind))selected.add(id.asText());
            kinds.put(kind,selected);
        }
        // 查看指定 Agent 包括它自己的主图，不递归授予其引用的其他工作流与库。
        var allowed=kinds.get("agents");
        if(!allowed.isEmpty()&&!kinds.get("workflows").contains("*")){
            String sql="SELECT workflow_id FROM agents";
            var rows=allowed.contains("*")?all(c,sql):all(c,sql+" WHERE id IN (SELECT value FROM json_each(?))",J.json(allowed));
            for(var r:rows)kinds.get("workflows").add(r.path("workflow_id").asText());
        }
        return new Principal(row.path("id").asText(),row.path("name").asText(),row.path("revision").asLong(),workspace,actions,kinds);
    }
    static void bind(Principal p){USER.set(p);}
    static void clear(){USER.remove();}
    public static Principal current(){return USER.get();}
    public static String actor(){return current()==null?"local":current().id();}
    public static String scope(){
        var u=current();
        return u==null?"local":u.workspace()+"/"+u.id()+"/"+u.revision();
    }
    public static boolean allowed(String action,String kind,String id){
        var u=current();
        return u==null||u.can(action,kind,id);
    }
    public static Set<String> visibleIds(String kind){
        var u=current();
        return u==null?null:u.ids(kind);
    }
    public static ApiError denied(){return new ApiError(403,"TEAM_DENIED","当前成员无此操作或对象权限。请核对授权范围。");}
    public static void require(String action,String kind,String id){
        if(!allowed(action,kind,id))throw denied();
    }
    public static void requireModel(String action, JsonNode binding) {
        require(action,"models",binding.path("id").asText());
        if (binding.has("backup")) require(action,"models",binding.path("backup").path("id").asText());
    }
    public static void requireModels(String action, JsonNode profile) {
        for (var binding : profile.path("nodes")) requireModel(action,binding);
    }
    public static boolean canReadModels(Principal reader, JsonNode profile) {
        for (var binding : profile.path("nodes")) if (!canReadModel(reader,binding)) return false;
        return true;
    }
    static boolean canReadModel(Principal reader, JsonNode binding) {
        return reader == null || (canRead(reader,binding,"models","id")
                && canRead(reader,binding.path("backup"),"models","id"));
    }
    public static void checkCurrent(Connection connection) throws SQLException {
        checkRevision(connection, current());
    }

    public static void checkRevision(Connection c,Principal u)throws SQLException{
        if(u==null)return;
        if(one(c,"SELECT 1 FROM team_members WHERE id=? AND active=1 AND revision=?",u.id(),u.revision())==null)
            throw new ApiError(403,"TEAM_REVOKED","成员权限已变更，请重新登录。");
    }
    public static void filter(SqlQuery query,String kind,String field){
        var ids=visibleIds(kind);
        if(ids!=null)query.add(" AND "+field+" IN (SELECT value FROM json_each(?))",J.json(ids));
    }
    // 参数为服务端的固定列名。ID 在写入权限时只能为 UUID。
    public static String restricted(String kind,String column){
        var ids=visibleIds(kind);
        if(ids==null)return "";
        if(ids.isEmpty())return " AND 1=0 ";
        var list=new StringJoiner(",");
        for(String id:ids)list.add("'"+Checks.uuid(id)+"'");
        return " AND "+column+" IN ("+list+") ";
    }
    public static JsonNode rows(JsonNode data,String kind){
        var ids=visibleIds(kind);
        if(ids==null)return data;
        if(data.path("items") instanceof ArrayNode rows){
            for(int i=rows.size()-1;i>=0;--i)if(!ids.contains(rows.get(i).path("id").asText()))rows.remove(i);
        }
        return data;
    }
    public static boolean masked(){return current()!=null&&!current().has("evidence");}
    public static void graph(JsonNode g){
        if(!canReadGraph(current(),g))throw denied();
    }
    // 核对已认领成员的当前权限时，不更换本次 HTTP 请求的登录身份。
    public static boolean canReadGraph(Principal reader,JsonNode g){
        if(reader==null)return true;
        for(var n:g.path("nodes")){
            var c=n.path("config");
            if(!canRead(reader,c,"knowledge","libraryId")||!canRead(reader,c,"functions","functionId")
                    ||!canRead(reader,c,"apis","apiId")||!canRead(reader,c,"workflows","workflowId")
                    ||!canRead(reader,c.path("origin"),"workflows","workflowId")
                    ||!canRead(reader,c,"models","modelId")||!canRead(reader,c,"models","backupModelId"))return false;
            for(JsonNode key:c.path("libraries"))if(!reader.can("view","knowledge",key.asText()))return false;
            for(JsonNode tool:c.path("mcpTools"))if(!reader.can("view","mcp",tool.asText().split("/",2)[0]))return false;
        }
        return true;
    }
    private static boolean canRead(Principal reader,JsonNode c,String kind,String field){
        String id=c.path(field).asText("");
        return id.isBlank()||reader.can("view",kind,id);
    }
    public static void validateBody(String route,JsonNode body){
        if(current()==null)return;
        if(route.equals("/runs")){
            require("debug","workflows",body.path("workflowId").asText(""));
            graph(body.path("graph"));
        }
        if(route.startsWith("/workflows"))graph(body.path("graph"));
        if(route.startsWith("/agents")){
            var config=body.path("config");
            for(var row:config.path("flows"))if(!canRead(current(),row,"workflows","workflowId"))throw denied();
            for(var id:config.path("preprocessors"))require("view","workflows",id.asText());
            for(var id:config.path("libraries"))require("view","knowledge",id.asText());
            for(var id:config.path("tools"))require("view","mcp",id.asText().split("/",2)[0]);
        }
    }
    static String qualityAgent(Connection c,int op,ObjectNode b)throws SQLException{
        String requested=b.path("agentId").asText("");
        String[] target=switch(op){
            case 4 -> new String[]{"requests","runId"};
            case 13,14 -> new String[]{"inspections","inspectionId"};
            case 16 -> new String[]{"outcomes","outcomeId"};
            case 20,21,22 -> new String[]{"repairs","repairId"};
            case 23 -> new String[]{"changes","candidateId"};
            case 26,27,28 -> new String[]{"batches","batchId"};
            case 29,30 -> new String[]{"knowledge_changes","knowledgeChangeId"};
            case 31 -> new String[]{"gates","gateId"};
            case 34,35,40,41,43,44 -> new String[]{"experiments","experimentId"};
            case 36 -> new String[]{"approvals","approvalId"};
            default -> null;
        };
        if(target!=null){
            var obj=one(c,"SELECT agent_id FROM quality_"+target[0]+" WHERE id=?",b.path(target[1]).asText());
            if(obj==null)throw denied();
            String actual=obj.path("agent_id").asText();
            if(!requested.isEmpty()&&!actual.equals(requested))throw denied();
            return actual;
        }
        if(requested.isBlank())throw denied();
        return Checks.uuid(requested);
    }
    public static String qualityAction(int op){
        return switch(op){
            case 1 -> "register";
            case 8,9,10,11,14,16,24,28,42 -> "review";
            case 18,21,22,45,48 -> "edit";
            case 30 -> "publishKnowledge";
            case 32,35,44 -> "apply";
            case 36 -> "approve";
            case 43 -> "stop";
            default -> "view";
        };
    }
    public static void checkQuality(Connection c,int op,ObjectNode b)throws SQLException{
        if(current()==null)return;
        checkRevision(c,current());
        String a=qualityAgent(c,op,b),action=qualityAction(op);
        if(op==42&&allowed("apply","agents",a))action="apply";
        if(op==36)require("view","agents",a);
        if(op==43){
            var exp=QualityStore.require(c,"experiments",b.path("experimentId").asText());
            if(exp.path("activeBps").asInt()==0)action="withdraw";
        }
        require(action,"agents",a);
        // 版本中心只读取本页与主动选择的历史，在同一事务中逐一核对这些版本的资源范围。
        if(op>=46&&op<=48)TeamEvidence.checkAgent(c,a,false);
        if(Set.of(1,3,4,5,12,13,14,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31,45).contains(op))
            TeamEvidence.checkAgent(c,a,true);
        if(op==29||op==30){
            var change=QualityStore.require(c,"knowledge_changes",b.path("knowledgeChangeId").asText());
            String key=change.path("libraryId").asText();
            if(!key.isEmpty())require(op==30?"publishKnowledge":"view","knowledge",key);
        }
        if(op==36){
            var approval=QualityStore.require(c,"approvals",b.path("approvalId").asText());
            if((approval.path("separateApproval").asBoolean()||TeamService.separate(c))&&actor().equals(approval.path("requestedBy").asText()))
                throw new ApiError(403,"APPROVAL_SEPARATION","本申请须由另一位已授权审核人决定。交接不会更改申请人。");
        }
    }
}

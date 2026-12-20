package local.modelui.execution;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.HashMap;
import java.util.Map;
import java.util.Set;
import local.modelui.access.TeamAccess;
import local.modelui.access.TeamService;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;

import static local.modelui.persistence.Db.all;
import static local.modelui.persistence.Db.exec;
import static local.modelui.persistence.Db.now;
import static local.modelui.persistence.Db.one;

/** 认领只记录同一次等待的跟进人。执行、审批、断点和排队时间均由原运行事务维护。 */
public final class RunWaiting {
    private static final long TIMEOUT=RunLimits.load(System.getenv()).waitTimeoutMs();
    private static final String CORE="""
        SELECT r.id AS runId, r.last_seq AS eventSeq, r.status, r.updated_ms, q.agent_id AS agentId,
               json_extract(a.config,'$.name') AS agentName
        """;
    private static final String TEAM="""
        , r.workflow_id, r.graph_json, h.revision AS assignmentRevision,
          m.id, m.name, m.revision, m.actions, m.resources
        """;
    private static final String OWNERS="""
         LEFT JOIN team_tasks h ON h.id=r.id AND h.agent_id=q.agent_id AND h.kind='run_wait'
         LEFT JOIN team_members m ON m.id=h.owner_id AND m.active=1 AND h.object_revision=r.last_seq
        """;
    private RunWaiting(){}

    private static String query(boolean team){
        return CORE+(team?TEAM:"")+RunCapacity.SOURCE+RunCapacity.LAST+
                " LEFT JOIN agents a ON a.id=q.agent_id "+(team?OWNERS:"")+
                " WHERE q.id IS NOT NULL AND r.terminal_ms IS NULL AND "+RunCapacity.WAITING;
    }

    public static ObjectNode list(Connection c,String agent)throws SQLException{
        boolean team=TeamAccess.current()!=null;
        var sql=query(team)+TeamAccess.restricted("agents","q.agent_id")+
                (agent==null?"":" AND q.agent_id=?")+" ORDER BY r.updated_ms,r.id";
        var items=J.arr();
        var members=new HashMap<String,TeamAccess.Principal>();
        int overdue=0;
        // 只取线上等待中的请求，含审批和断点。运行队列有硬上限，先核对权限再累计可见数。
        for(var row:all(c,sql,agent==null?new Object[0]:new Object[]{agent})){
            var item=project(c,row,members);
            if(item==null)continue;
            if(item.path("overdue").asBoolean())overdue++;
            items.add(item);
        }
        return J.obj("items",items,"total",items.size(),"overdue",overdue);
    }

    private static boolean visible(TeamAccess.Principal user,JsonNode row,JsonNode graph){
        return user.can("view","agents",row.path("agentId").asText())
                &&user.can("view","workflows",row.path("workflow_id").asText(null))
                &&TeamAccess.canReadGraph(user,graph);
    }

    private static ObjectNode project(Connection c,JsonNode row,Map<String,TeamAccess.Principal> members)throws SQLException{
        var user=TeamAccess.current();
        long age=Math.max(0,now()-row.path("updated_ms").asLong());
        var item=J.obj("agentId",row.get("agentId"),"runId",row.get("runId"),"eventSeq",row.path("eventSeq").asLong(),
                "revision",row.path("assignmentRevision").asLong(),"name",row.path("agentName").asText("历史 Agent"),
                "kind","waiting_approval".equals(row.path("status").asText())?"approval":"breakpoint",
                "waitingMs",age,"overdue",age>=TIMEOUT,"action",null,"owner",null);
        if(user==null)return item.put("owner","本机操作者");
        var graph=Checks.decoded(row,"graph_json");
        if(!visible(user,row,graph))return null;
        String owner=row.path("id").asText("");
        if(!owner.isBlank()){
            var holder=members.get(owner);
            if(holder==null){
                holder=TeamAccess.principal(c,row,user.workspace());
                members.put(owner,holder);
            }
            if(holder.has("debug")&&visible(holder,row,graph)){
                item.put("owner",holder.name());
                if(owner.equals(user.id()))item.put("action","release");
                return item;
            }
        }
        if(user.has("debug"))item.put("action","claim");
        return item;
    }

    private static ApiError stale(){
        return new ApiError(409,"WAITING_CHANGED","等待步骤或跟进人已经变化，请刷新待办后重试。");
    }

    public static ObjectNode assign(Connection c,String id,JsonNode body)throws SQLException{
        var user=TeamAccess.current();
        if(user==null||!user.has("view")||!user.has("debug"))throw TeamAccess.denied();
        TeamAccess.checkRevision(c,user);
        Checks.fields(body,"eventSeq","revision","action");
        long seq=Checks.positive(body.path("eventSeq"));
        var rev=body.path("revision");
        String action=body.path("action").asText("");
        if(!rev.isIntegralNumber()||!rev.canConvertToLong()||rev.asLong()<0||!Set.of("claim","release").contains(action))
            throw ApiError.invalid("请核对待办修订和认领操作。");
        var row=one(c,query(true)+" AND r.id=?",id);
        if(row==null)throw stale();
        var item=project(c,row,new HashMap<>());
        if(item==null)throw TeamAccess.denied();
        if(item.path("eventSeq").asLong()!=seq||item.path("revision").asLong()!=rev.asLong())throw stale();
        if(!action.equals(item.path("action").asText())){
            if("release".equals(action))throw TeamAccess.denied();
            throw stale();
        }
        boolean claim="claim".equals(action);
        String agent=item.path("agentId").asText(),owner=claim?user.id():"";
        // 保留退回后的修订号，拒绝同一页面旧认领请求重放。下一处断点或审批不会继承上次负责人。
        if(rev.asLong()==0){
            exec(c,"INSERT INTO team_tasks(id,agent_id,owner_id,kind,note,evidence_id,object_revision,revision,updated_ms) "+
                    "VALUES(?,?,?,'run_wait','',?,?,1,?)",id,agent,owner,id,seq,now());
        }else if(exec(c,"UPDATE team_tasks SET owner_id=?,object_revision=?,revision=revision+1,updated_ms=? "+
                "WHERE id=? AND agent_id=? AND kind='run_wait' AND revision=?",owner,seq,now(),id,agent,rev.asLong())!=1)
            throw stale();
        TeamService.log(c,user.id(),"handover",id,(claim?"认领":"退回")+"线上待办，等待事件 "+seq,200);
        item.put("revision",rev.asLong()+1).put("action",claim?"release":"claim");
        if(claim)item.put("owner",user.name());else item.putNull("owner");
        return item;
    }
}

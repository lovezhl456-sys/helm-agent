package local.modelui.web;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.Map;
import java.util.Set;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.execution.RunWaiting;
import local.modelui.quality.data.QualityPopulation;

import static local.modelui.persistence.Db.all;
import static local.modelui.persistence.Db.now;
import static local.modelui.persistence.Db.one;
import static local.modelui.persistence.Db.stamp;

/** 工作台所有数字来自同一次只读事务。请求按受理、巡检按结束、待办按当前状态计算。 */
final class Overview {
    private final long from,to;
    private final String agent,sort,type;
    private final int page,trafficPage;
    private static final int PAGE=12;
    private static final Set<String> TYPES=Set.of("","rollback","failed","review","repair","approval","blocked");

    Overview(Map<String,String> q){
        Checks.known(q,"agentId","from","to","sort","type","page","trafficPage");
        agent=Checks.optionalId(q,"agentId");
        if(agent!=null)TeamAccess.require("view","agents",agent);
        Long start=Checks.number(q.get("from")),end=Checks.number(q.get("to"));
        if(start==null||end==null||start<0||start>=end||end>253402300799999L)throw ApiError.invalid("请选择有效的起止日期。");
        from=start;to=end;
        page=Checks.limit(q.get("page"),1,1000000);
        trafficPage=Checks.limit(q.get("trafficPage"),1,1000000);
        sort=q.getOrDefault("sort","priority");
        type=q.getOrDefault("type","");
        if(!Set.of("priority","time").contains(sort)||!TYPES.contains(type))throw ApiError.invalid("待办的类型或排序方式无效。");
    }

    private String scope(String column){
        // 当前成员的可见范围先作用于明细，再按对象汇总。单 Agent 的编号已通过 UUID 与权限校验。
        return agent==null?TeamAccess.restricted("agents",column):" AND "+column+"='"+agent+"' ";
    }

    ObjectNode read(Connection c)throws SQLException{
        TeamAccess.checkRevision(c,TeamAccess.current());
        if(agent!=null&&one(c,"SELECT id FROM agents WHERE id=?",agent)==null)
            throw new ApiError(404,"AGENT_NOT_FOUND","所选 Agent 已不存在，请重新选择。");
        var result=J.obj("agentId",agent,"from",from,"to",to,"asOf",now(),"pageSize",PAGE);
        result.set("requests",requests(c));
        var traffic=one(c,"""
            SELECT COUNT(*) AS onlineAccepted,
                   COUNT(CASE WHEN json_extract(r.doc,'$.trafficPurpose')='acceptance' THEN 1 END) AS acceptance,
                   COUNT(CASE WHEN json_extract(r.doc,'$.trafficPurpose')='shadow' THEN 1 END) AS shadow,
                   COUNT(CASE WHEN json_extract(r.doc,'$.trafficPurpose')='business' THEN 1 END) AS business
              FROM quality_requests r WHERE json_extract(r.doc,'$.trafficSource')='online'
               AND coalesce(json_extract(r.doc,'$.acceptedMs'),r.created_ms)>=?
               AND coalesce(json_extract(r.doc,'$.acceptedMs'),r.created_ms)<?
            """+scope("r.agent_id"),from,to);
        traffic.put("unspecified",traffic.path("onlineAccepted").asLong()-traffic.path("acceptance").asLong()
                -traffic.path("shadow").asLong()-traffic.path("business").asLong());
        traffic.put("decisionPurpose",QualityPopulation.PURPOSE);
        result.set("traffic",traffic);
        result.set("inspections",inspections(c));
        result.set("repairs",one(c,"""
            SELECT count(*) AS total,
              count(CASE WHEN state='completed' THEN 1 END) AS completed,
              count(CASE WHEN state='failed' THEN 1 END) AS failed
            FROM quality_repairs WHERE created_ms>=? AND created_ms<? AND json_extract(doc,'$.repairMode')='auto'
            """+scope("agent_id"),from,to));
        result.set("tasks",tasks(c));
        result.set("waiting",RunWaiting.list(c,agent));
        result.set("experiments",experiments(c));
        result.set("recent",all(c,"""
            SELECT a.id,json_extract(a.config,'$.name') AS name,a.revision,a.updated_ms AS updatedMs,
                   w.id AS workflowId,w.revision AS workflowRevision
            FROM agents a LEFT JOIN workflows w ON w.id=a.workflow_id AND w.deleted_ms IS NULL
            WHERE 1=1
            """+scope("a.id")+" ORDER BY a.updated_ms DESC,a.id LIMIT 6"));
        return result;
    }

    private ObjectNode requests(Connection c)throws SQLException{
        var result=one(c,"""
            SELECT count(*) AS total,
              count(CASE WHEN r.state='succeeded' THEN 1 END) AS succeeded,
              count(CASE WHEN r.state='failed' THEN 1 END) AS failed,
              count(CASE WHEN r.state='cancelled' THEN 1 END) AS cancelled,
              count(CASE WHEN r.state='succeeded' AND
                  (EXISTS(SELECT 1 FROM run_events v WHERE v.run_id=r.id AND v.kind='node.degraded')
                  OR EXISTS(SELECT 1 FROM quality_steps s WHERE s.parent_id=r.id
                    AND json_extract(s.doc,'$.output.degradation.nodeId') IS NOT NULL)) THEN 1 END) AS degraded
            FROM quality_requests r
            WHERE coalesce(json_extract(r.doc,'$.acceptedMs'),r.created_ms)>=?
              AND coalesce(json_extract(r.doc,'$.acceptedMs'),r.created_ms)<?
            """+" AND "+QualityPopulation.requests("r")+scope("r.agent_id"),from,to);
        int terminal=result.path("succeeded").asInt()+result.path("failed").asInt()+result.path("cancelled").asInt();
        result.put("terminal",terminal).put("active",result.path("total").asInt()-terminal);
        // 仅计入原业务动作上有终态凭据的结果。历史控制变量回归产生的模拟返回不进入该表。
        result.put("settled",one(c,"""
            SELECT count(*) AS n FROM quality_outcomes o JOIN quality_requests r
              ON r.id=json_extract(o.doc,'$.runId') AND r.agent_id=o.agent_id
            WHERE o.state='succeeded' AND json_extract(o.doc,'$.evidenceId') IS NOT NULL
              AND coalesce(json_extract(r.doc,'$.acceptedMs'),r.created_ms)>=?
              AND coalesce(json_extract(r.doc,'$.acceptedMs'),r.created_ms)<?
            """+" AND "+QualityPopulation.requests("r")+scope("r.agent_id"),from,to).path("n").asLong());
        final String debugAgent="coalesce(s.agent_id,a.id)";
        String debugScope=scope(debugAgent);
        if(agent==null&&TeamAccess.visibleIds("agents")!=null)
            debugScope=" AND ("+debugAgent+" IS NULL OR (1=1 "+debugScope+")) ";
        result.put("debug",one(c,"""
            SELECT count(*) AS n FROM runs r
              LEFT JOIN agent_turns t ON r.id=t.run_id LEFT JOIN agent_sessions s ON s.id=t.session_id
              LEFT JOIN agents a ON r.workflow_id=a.workflow_id
            WHERE r.created_ms>=? AND r.created_ms<? AND NOT EXISTS (SELECT 1 FROM quality_requests q WHERE r.id=q.id)
            """+debugScope+TeamAccess.restricted("workflows","r.workflow_id"),from,to).path("n").asLong());
        result.put("replay",one(c,"""
            SELECT count(*) AS n FROM quality_cases WHERE created_ms>=? AND created_ms<?
              AND json_extract(doc,'$.side')='candidate'
            """+scope("agent_id"),from,to).path("n").asLong());
        return result;
    }

    private ObjectNode inspections(Connection c)throws SQLException{
        // 没有发现问题并不证明本次已评。必须有逐项通过凭据、明确不合格或人工复核结论。
        var stats=one(c,"""
          SELECT count(*) AS total,
            count(CASE WHEN failed=1 THEN 1 END) AS problems,
            count(CASE WHEN failed=1 OR (missing=0 AND passed=1) THEN 1 END) AS evaluated,
            count(CASE WHEN failed=0 AND (missing=1 OR (passed=0 AND state='completed')) THEN 1 END) AS unknown
          FROM (
            SELECT i.state,
              CASE WHEN EXISTS(SELECT 1 FROM quality_findings f WHERE f.parent_id=i.id
                    AND f.state IN ('fail','confirmed')) THEN 1 ELSE 0 END AS failed,
              CASE WHEN EXISTS(SELECT 1 FROM quality_inspection_turns t WHERE t.parent_id=i.id
                    AND json_extract(t.doc,'$.passedItems') IS NOT NULL AND json_extract(t.doc,'$.passedItems')<>'{}')
                   OR EXISTS(SELECT 1 FROM quality_findings f WHERE f.parent_id=i.id AND f.state='rejected')
                   THEN 1 ELSE 0 END AS passed,
              CASE WHEN json_extract(i.doc,'$.evidenceGap')=1 OR EXISTS(SELECT 1 FROM quality_findings f
                   WHERE f.parent_id=i.id AND f.state IN ('unknown','needs_evidence')) THEN 1 ELSE 0 END AS missing
            FROM quality_inspections i
            WHERE json_extract(i.doc,'$.endedAt')>=? AND json_extract(i.doc,'$.endedAt')<?
          """+" AND "+QualityPopulation.sessions("i")+scope("i.agent_id")+") evaluated_sessions",stamp(from),stamp(to));
        stats.put("unscored",stats.path("total").asInt()-stats.path("evaluated").asInt()-stats.path("unknown").asInt());
        return stats;
    }

    // 仅向前端发出固定类型、对象编号和时间，避免把用户原话和待审正文带到入口页。
    private static String source(String kind,int priority,String table,String condition,String target){
        return "SELECT '"+kind+"' AS kind,"+priority+" AS urgency,t.id,t.agent_id,"+target+
            " AS target,t.updated_ms FROM quality_"+table+" t WHERE "+condition;
    }

    private ObjectNode tasks(Connection c)throws SQLException{
        String union=String.join(" UNION ALL ",
            source("rollback",0,"experiments","t.state='rolled_back'","t.id"),
            source("failed",1,"requests","t.state='failed' AND "+QualityPopulation.requests("t"),"t.id"),
            source("approval",2,"approvals","t.state='pending'","t.parent_id"),
            source("repair",3,"repairs","t.state='awaiting_confirmation'","t.id"),
            source("blocked",4,"gates","json_extract(t.doc,'$.decision')='blocked' AND NOT EXISTS ("+
                "SELECT 1 FROM quality_gates n WHERE n.agent_id=t.agent_id AND n.created_ms>t.created_ms "+
                "AND json_extract(n.doc,'$.candidateId')=json_extract(t.doc,'$.candidateId'))","t.id"),
            source("review",5,"findings","t.state IN ('fail','unknown','needs_evidence')","t.parent_id"));
        String jobs=" FROM ("+union+") jobs JOIN agents a ON a.id=jobs.agent_id ";
        String scoped=" WHERE 1=1 "+scope("jobs.agent_id");
        var counts=J.obj();
        int allCount=0;
        for(var count:all(c,"SELECT jobs.kind,count(*) AS n "+jobs+scoped+" GROUP BY jobs.kind")){
            int n=count.path("n").asInt();
            counts.put(count.path("kind").asText(),n);allCount+=n;
        }
        if(!type.isEmpty())scoped+=" AND jobs.kind='"+type+"'";
        String owners=TeamAccess.current()==null?"":" LEFT JOIN team_tasks h ON h.agent_id=jobs.agent_id AND h.id="+
            "CASE WHEN jobs.kind='review' THEN jobs.target ELSE jobs.id END LEFT JOIN team_members m ON m.id=h.owner_id ";
        var rows=all(c,"""
            SELECT jobs.kind,jobs.id,jobs.agent_id AS agentId,jobs.target,jobs.updated_ms AS updatedMs,
                   json_extract(a.config,'$.name') AS name,
            """+(owners.isEmpty()?"NULL":"m.name")+" AS owner"+jobs+owners+scoped+" ORDER BY "+(sort.equals("priority")?"jobs.urgency,":"")+
            "jobs.updated_ms DESC,jobs.id,jobs.kind LIMIT ? OFFSET ?",PAGE,(page-1)*PAGE);
        return J.obj("counts",counts,"total",allCount,"filtered",type.isEmpty()?allCount:counts.path(type).asInt(),
            "page",page,"items",rows);
    }

    private ObjectNode experiments(Connection c)throws SQLException{
        String filter=" FROM quality_experiments e JOIN agents a ON a.id=e.agent_id WHERE "+
            "(e.state IN ('active','created') OR EXISTS(SELECT 1 FROM quality_exposures y WHERE y.parent_id=e.id "+
            "AND y.created_ms>=? AND y.created_ms<? AND "+QualityPopulation.exposures("y")+"))"+scope("e.agent_id");
        var total=one(c,"SELECT count(*) AS n "+filter,from,to);
        var list=all(c,"""
            SELECT e.id,e.agent_id AS agentId,json_extract(a.config,'$.name') AS name,e.state,
              json_extract(e.doc,'$.candidateId') AS candidateId,json_extract(e.doc,'$.activeBps') AS activeBps,
              (SELECT json_extract(p.doc,'$.targetBps') FROM quality_approvals p
                 WHERE p.parent_id=e.id AND p.state IN ('pending','approved') LIMIT 1) AS pendingBps,
              (SELECT count(*) FROM quality_exposures x WHERE x.parent_id=e.id
                AND x.created_ms>=? AND x.created_ms<? AND json_extract(x.doc,'$.arm') IN ('A','B')
                AND coalesce(json_extract(x.doc,'$.monitoringOnly'),0)=0 AND %s) AS exposures,
              (SELECT count(*) FROM quality_exposures x WHERE x.parent_id=e.id
                AND x.created_ms>=? AND x.created_ms<? AND json_extract(x.doc,'$.arm')='B'
                AND coalesce(json_extract(x.doc,'$.monitoringOnly'),0)=0 AND %s) AS candidateExposures
            """.formatted(QualityPopulation.exposures("x"),QualityPopulation.exposures("x"))+filter+" ORDER BY e.updated_ms DESC,e.id LIMIT ? OFFSET ?",
            from,to,from,to,from,to,PAGE,(trafficPage-1)*PAGE);
        return J.obj("total",total.path("n"),"page",trafficPage,"items",list);
    }
}

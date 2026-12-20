package local.modelui.quality.traffic;

import com.fasterxml.jackson.databind.JsonNode;
import java.sql.Connection;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import local.modelui.quality.data.QualityInspectionEvidence;
import local.modelui.quality.data.QualityPopulation;

import static local.modelui.quality.data.QualityData.text;

/** 一次读取阶段所需证据。问题和回执各自按请求关联，避免同一请求的多笔操作、多项问题相乘。 */
final class QualityStageEvidence {
    record Scope(String agent,String experiment,String stage,boolean promoted){
        Scope(JsonNode exp,JsonNode stage){this(text(exp,"agentId"),text(exp,"id"),text(stage,"id"),stage.path("targetBps").asInt()==10000);}
    }
    record Outcome(String id,String action,String status){}
    record Finding(String item,String status){}
    static final class Sample {
        final String run,arm,release,session,user,status;
        final long created,latency;
        final boolean monitoring,random;
        final Set<String> passed=new HashSet<>();
        final List<Outcome> outcomes=new ArrayList<>();
        final List<Finding> findings=new ArrayList<>();
        Sample(ResultSet r)throws SQLException{
            run=r.getString("id");arm=value(r,"arm");release=value(r,"release_id");
            session=value(r,"session_key");user=value(r,"subject");status=value(r,"status");
            created=r.getLong("created_ms");
            long started=r.getLong("accepted_ms"),ended=r.getLong("terminal_ms");
            latency=started>0&&ended>=started?ended-started:-1;
            monitoring=r.getBoolean("monitored");
            String proof=r.getString("passed");
            if(proof!=null){
                JsonNode items=J.parse(proof);
                items.fields().forEachRemaining(entry->{
                    if(QualityInspectionEvidence.verifiedPass(run,entry.getValue()))passed.add(entry.getKey());
                });
            }
            String reasons=r.getString("reasons");
            random=reasons!=null&&J.parse(reasons).valueStream().anyMatch(n->"random".equals(n.asText()));
        }
        private static String value(ResultSet r,String column)throws SQLException{
            return Objects.toString(r.getString(column),"").strip();
        }
    }

    final Map<String,Sample> rows=new HashMap<>();
    private final Scope scope;
    private final boolean mysql;
    private QualityStageEvidence(Scope scope,boolean mysql){this.scope=scope;this.mysql=mysql;}

    static QualityStageEvidence load(Connection c,Scope scope,long from,long to,boolean items,boolean business,
                                     boolean checkSource,Set<String> changed)throws SQLException{
        var data=new QualityStageEvidence(scope,Db.mysql(c));
        data.read(c,from,to,items,business,checkSource,changed);
        return data;
    }

    /** 只选择计数所需的字段。内存快照不保留输入、答复、业务操作号和证据原文。 */
    private void read(Connection c,long from,long to,boolean items,boolean business,boolean checkSource,Set<String> changed)throws SQLException{
        String stage=mysql?"e.stage_id":"json_extract(e.doc,'$.stageId')";
        String links=mysql?"e.arm,e.release_id,r.accepted_ms,r.terminal_ms":
                "json_extract(e.doc,'$.arm') AS arm,json_extract(e.doc,'$.releaseId') AS release_id,"
                +"json_extract(r.doc,'$.acceptedMs') AS accepted_ms,json_extract(r.doc,'$.terminalMs') AS terminal_ms";
        String owner="e.parent_id=? AND "+stage+"=?";
        var args=new ArrayList<Object>(List.of(scope.agent,scope.experiment,scope.stage));
        // 只有全量版本额外核对后续实验中实际执行它的基线流量。新实验仍按自己的 A/B 归组。
        String subject="json_extract(e.doc,'$.subjectHash')",extra="";
        if(scope.promoted){
            owner="(("+owner+") OR (json_extract(e.doc,'$.stablePromotionExperimentId')=? "
                    +"AND json_extract(e.doc,'$.stablePromotionStageId')=?))";
            args.add(scope.experiment);args.add(scope.stage);
            String baseline="json_extract(e.doc,'$.stablePromotionExperimentId') IS NOT NULL";
            subject="CASE WHEN "+baseline+" THEN json_extract(e.doc,'$.stableSubjectHash') ELSE "+subject+" END";
            extra=baseline+" OR ";
        }
        String where=" WHERE e.agent_id=? AND "+owner+" AND e.state='executed' AND e.created_ms>=? AND e.created_ms<?";
        args.add(from);args.add(to);
        if(changed!=null){
            if(changed.isEmpty())return;
            where+=" AND e.id IN ("+String.join(",",Collections.nCopies(changed.size(),"?"))+")";
            args.addAll(changed);
        }
        String sql="""
                SELECT e.id,e.created_ms,r.state AS status,
                       json_extract(e.doc,'$.sessionKey') AS session_key,%s AS subject,
                       CASE WHEN %s json_extract(e.doc,'$.monitoringOnly')=1 OR json_extract(e.doc,'$.reason')='promoted'
                         OR json_extract(r.doc,'$.assignment.monitoringOnly')=1 OR json_extract(r.doc,'$.assignment.reason')='promoted'
                         THEN 1 ELSE 0 END AS monitored,
                """.formatted(subject,extra)+links+","+(items?"json_extract(t.doc,'$.passedItems')":"NULL")+" AS passed,"
                +(items&&checkSource?"json_extract(i.doc,'$.reasons')":"NULL")+" AS reasons"
                +" FROM quality_exposures e JOIN quality_requests r ON r.id=e.id AND r.agent_id=e.agent_id"
                +(items?" LEFT JOIN quality_inspection_turns t ON t.id=e.id AND t.agent_id=e.agent_id":"")
                +(items&&checkSource?" LEFT JOIN quality_inspections i ON i.id=t.parent_id AND i.agent_id=e.agent_id":"")
                +where+" AND "+QualityPopulation.requests("r");
        try(var query=Db.statement(c,sql,args.toArray());var r=query.executeQuery()){
            while(r.next()){
                var sample=new Sample(r);
                rows.put(sample.run,sample);
            }
        }
        if(rows.isEmpty())return;
        if(items){
            String findings="SELECT e.id,json_extract(f.doc,'$.itemId') AS item,json_extract(f.doc,'$.status') AS status"
                    +" FROM quality_exposures e JOIN quality_findings f ON f.agent_id=e.agent_id AND "
                    +(mysql?"f.run_id":"json_extract(f.doc,'$.runId')")+"=e.id"+where;
            try(var query=Db.statement(c,findings,args.toArray());var r=query.executeQuery()){
                while(r.next()){
                    var sample=rows.get(r.getString("id"));
                    if(sample!=null)sample.findings.add(new Finding(Sample.value(r,"item"),Sample.value(r,"status")));
                }
            }
        }
        if(business){
            String outcomes="""
                    SELECT e.id,o.id AS operation,o.state AS status,json_extract(o.doc,'$.actionType') AS action_type,
                           json_extract(o.doc,'$.simulated') AS simulated,json_extract(o.doc,'$.resultSource') AS source
                    FROM quality_exposures e JOIN quality_outcomes o ON o.parent_id=e.id AND o.agent_id=e.agent_id
                    """+where;
            try(var query=Db.statement(c,outcomes,args.toArray());var r=query.executeQuery()){
                while(r.next()){
                    var sample=rows.get(r.getString("id"));
                    String simulated=Sample.value(r,"simulated");
                    if(sample==null||"1".equals(simulated)||"true".equals(simulated)
                            ||Set.of("simulated","sandbox","history").contains(Sample.value(r,"source")))continue;
                    sample.outcomes.add(new Outcome(r.getString("operation"),Sample.value(r,"action_type"),Sample.value(r,"status")));
                }
            }
        }
    }
}

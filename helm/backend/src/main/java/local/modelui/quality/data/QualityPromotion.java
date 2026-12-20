package local.modelui.quality.data;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import local.modelui.persistence.Db;

import static local.modelui.quality.data.QualityData.doc;
import static local.modelui.quality.data.QualityData.text;
import static local.modelui.quality.data.QualityStore.get;

/** 实验占用与当前稳定版的升稳记录分开。历史只能沿同一发布物的已批准、已生效链核对。 */
public final class QualityPromotion {
    private QualityPromotion(){}
    public static final String STABLE="stablePromotionExperimentId",BASE="baselinePromotionExperimentId";
    public static final String STAGE="stablePromotionStageId";

    // 旧绑定没有独立字段。只接纳唯一的同 Agent、同发布物、同基线的全量生效记录。
    // 核对当时的冻结报告和回执，不用今天的离线准入条件淘汰仍在服务的稳定版本。
    private static ObjectNode verified(Connection c,JsonNode owner,String field,String release)throws SQLException{
        String a=text(owner,"agentId"),hint=text(owner,field);
        if(release.isBlank()||a.isBlank()||owner.has(field)&&hint.isBlank())return null;
        var found=Db.all(c,"""
            SELECT e.doc FROM quality_experiments e
              JOIN quality_releases r ON r.agent_id=e.agent_id AND r.id=?
                AND json_extract(r.doc,'$.baseReleaseId')=json_extract(e.doc,'$.baselineReleaseId')
              JOIN quality_releases b ON b.agent_id=e.agent_id AND b.id=json_extract(e.doc,'$.baselineReleaseId') AND b.id<>r.id
              JOIN quality_changes q ON q.agent_id=e.agent_id AND q.id=json_extract(e.doc,'$.candidateId')
                AND json_extract(q.doc,'$.releaseId')=r.id AND json_extract(q.doc,'$.baseReleaseId')=b.id
              JOIN quality_gates g ON g.agent_id=e.agent_id AND g.id=json_extract(e.doc,'$.gateId')
                AND json_extract(g.doc,'$.candidateId')=q.id AND json_extract(g.doc,'$.decision')='pass'
                AND json_extract(g.doc,'$.reportDigest')=json_extract(e.doc,'$.gateDigest')
              JOIN quality_stages s ON s.parent_id=e.id AND s.agent_id=e.agent_id AND s.id=json_extract(e.doc,'$.currentStageId')
                AND s.state='active' AND json_extract(s.doc,'$.targetBps')=10000
              JOIN quality_approvals p ON p.parent_id=e.id AND p.agent_id=e.agent_id AND p.id=json_extract(s.doc,'$.approvalId')
                AND p.state='applied' AND json_extract(p.doc,'$.stageId')=s.id AND json_extract(p.doc,'$.targetBps')=10000
                AND json_extract(p.doc,'$.decision')='approve' AND json_extract(p.doc,'$.status')='applied'
                AND json_extract(p.doc,'$.candidateId')=q.id AND json_extract(p.doc,'$.baselineReleaseId')=b.id
              JOIN quality_reports h ON h.parent_id=e.id AND h.agent_id=e.agent_id AND h.id=json_extract(p.doc,'$.reportId')
                AND h.state='frozen' AND json_extract(h.doc,'$.targetStageId')=s.id
                AND json_extract(h.doc,'$.reportDigest')=json_extract(p.doc,'$.reportDigest')
                AND json_extract(h.doc,'$.report.reportDigest')=json_extract(p.doc,'$.reportDigest')
              JOIN quality_effects f ON f.parent_id=e.id AND f.agent_id=e.agent_id AND f.state='applied'
                AND json_extract(f.doc,'$.approvalId')=p.id AND json_extract(f.doc,'$.stageId')=s.id
                AND json_extract(f.doc,'$.effectId')=json_extract(p.doc,'$.effectId') AND json_extract(f.doc,'$.targetBps')=10000
                AND CAST(json_extract(f.doc,'$.applied') AS CHAR) IN ('true','1')
             WHERE e.agent_id=? AND e.state='completed' AND json_extract(e.doc,'$.candidateReleaseId')=r.id
                AND json_extract(e.doc,'$.activeBps')=10000
            """+(hint.isEmpty()?"":" AND e.id=?")+" LIMIT 2",hint.isEmpty()?new Object[]{release,a}:new Object[]{release,a,hint});
        if(found.size()!=1)return null;
        var prior=doc((ObjectNode)found.get(0));
        if(!"completed".equals(text(prior,"status"))||!release.equals(text(prior,"candidateReleaseId")))return null;
        String previous=text(owner,"previousStableReleaseId");
        // 旧服务全量退流会把 previousStableReleaseId 留为自身，不能把它当作下一次回退目标。
        if(STABLE.equals(field)&&!previous.isEmpty()&&!release.equals(previous)
                &&!previous.equals(text(prior,"baselineReleaseId")))return null;
        return prior;
    }
    public static ObjectNode stable(Connection c,JsonNode binding)throws SQLException{
        return verified(c,binding,STABLE,text(binding,"stableReleaseId"));
    }
    public static ObjectNode baseline(Connection c,JsonNode experiment)throws SQLException{
        return verified(c,experiment,BASE,text(experiment,"baselineReleaseId"));
    }
    public static void bind(ObjectNode binding,String stable,JsonNode promotion,JsonNode running){
        binding.put("stableReleaseId",stable);
        binding.remove("previousStableReleaseId");
        binding.remove("experimentId");
        binding.remove("runningExperimentId");
        if(promotion==null)binding.putNull(STABLE);
        else{
            binding.set(STABLE,promotion.get("id"));
            binding.set("previousStableReleaseId",promotion.get("baselineReleaseId"));
            binding.set("experimentId",promotion.get("id"));
        }
        if(running!=null){
            binding.set("experimentId",running.get("id"));
            binding.set("runningExperimentId",running.get("id"));
        }
        binding.put("routeRevision",binding.path("routeRevision").asLong()+1);
    }

    // 常规受理只读已校验的关联。升级前遗留的活动实验只在没有该字段时按证据恢复。
    public static ObjectNode monitor(Connection c,JsonNode owner,boolean stable)throws SQLException{
        String field=stable?STABLE:BASE,release=text(owner,stable?"stableReleaseId":"baselineReleaseId");
        if(!owner.has(field))return verified(c,owner,field,release);
        String key=text(owner,field);
        if(key.isEmpty())return null;
        var e=get(c,"experiments",key);
        return e!=null&&"completed".equals(text(e,"status"))&&release.equals(text(e,"candidateReleaseId"))
                &&text(owner,"agentId").equals(text(e,"agentId"))?e:null;
    }
}

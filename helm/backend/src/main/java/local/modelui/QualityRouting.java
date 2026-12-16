package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.*;
import java.sql.*;
import java.util.*;
import static local.modelui.QualityOperations.*;
import static local.modelui.QualityStore.*;

/** 分流只在可信线上入口运行。首轮决定资格，逐轮核实停流及实际发布物。 */
final class QualityRouting {
    static ObjectNode route(Connection c,ObjectNode session,ObjectNode request)throws SQLException{
        if(!"online".equals(text(request,"trafficSource")))return J.obj();
        String purpose=text(request,"trafficPurpose");
        if(session.hasNonNull("trafficPurpose")&&!purpose.equals(text(session,"trafficPurpose")))
            throw new ApiError(409,"SESSION_PURPOSE_CHANGED","接入来源用途已变化，请新建会话。");
        session.put("trafficPurpose",purpose);
        if(!QualityPopulation.eligible(request))return J.obj();
        String a=text(request,"agentId"),key=text(session,"sessionKey");
        var exp=doc(Db.one(c,"SELECT doc FROM quality_experiments WHERE agent_id=? AND state='active'",a));
        if(exp==null){
            var binding=require(c,"bindings",a);
            var current=QualityPromotion.monitor(c,binding,true);
            if(current==null)return J.obj();
            // 晋升后按稳定版监测风险。保留首次未入组的原因，不能把后补标识当作实验曝光。
            var prior=assignment(c,text(current,"id"),key);
            boolean excluded=prior!=null&&"excluded".equals(text(prior,"arm"));
            return J.obj("experimentId",current.get("id"),"stageId",current.get("currentStageId"),
                    "arm",excluded?"excluded":"B","assignedReleaseId",current.get("candidateReleaseId"),
                    "reason",excluded?text(prior,"reason"):"promoted","monitoringOnly",true,
                    "subjectHash",userHash(text(current,"id"),text(request,"userId")));
        }
        String experiment=text(exp,"id"),stage=text(exp,"currentStageId");
        ObjectNode prior=assignment(c,experiment,key);
        if(prior!=null){
            prior.put("stageId",stage);
            return monitorBaseline(c,exp,prior,request);
        }
        var row=base(a,experiment,"assigned","assignmentId");
        String mode=text(exp,"routingMode"),user=text(request,"userId"),arm="excluded",reason="";
        row.put("experimentId",experiment).put("stageId",stage).put("sessionKey",key).put("routingMode",mode).put("trafficPurpose",purpose);
        if(!user.isBlank())row.put("subjectHash",userHash(experiment,user));
        if(session.hasNonNull("lastTurnId"))reason="session_preexisting";
        else if(mode.equals("user_hash")){
            if(user.isBlank())reason="missing_user_id";
            else{
                int bucket=(int)(Long.parseLong(J.hash(J.arr(experiment,text(exp,"salt"),user)).substring(0,8),16)%10000);
                arm=bucket<exp.path("activeBps").asInt()?"B":"A";
                row.put("bucket",bucket);
            }
        }else{
            JsonNode group=request.path("upstreamGroup");String groupKey=text(group,"groupKey");
            String source=text(exp,"effectSource");
            if(groupKey.isBlank())reason="missing_upstream_group";
            else if(!text(group,"experimentId").equals(experiment))reason="wrong_experiment";
            else if(!source.isBlank()&&!source.equals(text(session,"sourceSystem")))reason="wrong_source";
            else if(!group.hasNonNull("sourceRevision")||!group.path("sourceRevision").equals(exp.path("sourceRevision")))reason="stale_group";
            else{
                String assigned=exp.path("groupMapping").path(groupKey).asText("");
                if(Set.of("A","B").contains(assigned))arm=assigned;
                else reason="unknown_group";
                row.put("groupKey",groupKey).set("sourceRevision",exp.get("sourceRevision"));
                if(!text(group,"unitId").isBlank())row.put("subjectHash",J.hash(J.arr(experiment,text(group,"unitId"))));
            }
        }
        row.put("arm",arm).put("reason",reason).put("assignedAt",Db.stamp(Db.now()));
        row.set("assignedReleaseId",exp.get(arm.equals("B")?"candidateReleaseId":"baselineReleaseId"));
        return monitorBaseline(c,exp,save(c,"assignments",row),request);
    }

    // 一轮只写一条曝光。A 组或未入组实际服务的稳定版本仍接受上一代的风险监测。
    private static ObjectNode monitorBaseline(Connection c,JsonNode experiment,ObjectNode assignment,JsonNode request)throws SQLException{
        if(!assignment.path("assignedReleaseId").equals(experiment.path("baselineReleaseId")))return assignment;
        var prior=QualityPromotion.monitor(c,experiment,false);
        if(prior!=null){
            assignment.set(QualityPromotion.STABLE,prior.get("id"));
            assignment.set(QualityPromotion.STAGE,prior.get("currentStageId"));
            assignment.put("stableSubjectHash",userHash(text(prior,"id"),text(request,"userId")));
        }
        return assignment;
    }

    private static ObjectNode assignment(Connection c,String experiment,String key)throws SQLException{
        String sql=Db.mysql(c)
                ?"SELECT doc FROM quality_assignments WHERE parent_id=? AND session_key=?"
                :"SELECT doc FROM quality_assignments WHERE parent_id=? AND json_extract(doc,'$.sessionKey')=?";
        return doc(Db.one(c,sql,experiment,key));
    }
    static boolean monitor(JsonNode record){
        return record.path("monitoringOnly").asBoolean()||"promoted".equals(text(record,"reason"));
    }
    private static String userHash(String experiment,String user){
        return user.isBlank()?null:J.hash(J.arr(experiment,user));
    }

    static void exposed(Connection c,ObjectNode request)throws SQLException{
        if(!"online".equals(text(request,"trafficSource")))return;
        String runId=text(request,"runId");var assignment=request.path("assignment");
        if(get(c,"exposures",runId)!=null)return;
        String experiment=text(assignment,"experimentId");
        var exposure=J.obj("id",runId,"agentId",request.get("agentId"),"parentId",experiment.isBlank()?null:experiment,
                "runId",runId,"sessionKey",request.get("sessionKey"),"turnId",request.get("turnId"),
                "experimentId",assignment.get("experimentId"),"stageId",assignment.get("stageId"),
                "arm",assignment.get("arm"),"subjectHash",assignment.get("subjectHash"),
                "assignedReleaseId",assignment.get("assignedReleaseId"),"releaseId",request.get("releaseId"),
                "acceptedMs",request.get("acceptedMs"),"executedAt",Db.stamp(Db.now()),"status","executed");
        exposure.put("monitoringOnly",monitor(assignment)).set("reason",assignment.get("reason"));
        for(String key:List.of(QualityPromotion.STABLE,QualityPromotion.STAGE,"stableSubjectHash"))
            if(assignment.hasNonNull(key))exposure.set(key,assignment.get(key));
        exposure.set("trafficPurpose",request.get("trafficPurpose"));
        save(c,"exposures",exposure);
    }
    static boolean stopped(Connection c,String runId)throws SQLException{
        var r=Db.one(c,"""
            SELECT 1 FROM quality_requests r
            JOIN quality_experiments e ON e.id IN (json_extract(r.doc,'$.assignment.experimentId'),
                                                   json_extract(r.doc,'$.assignment.stablePromotionExperimentId'))
            WHERE r.id=? AND e.state IN ('rolled_back','stopped')
              AND (json_extract(r.doc,'$.releaseId')=json_extract(e.doc,'$.candidateReleaseId')
                OR (json_extract(e.doc,'$.baselineStopped') IS NOT NULL
                    AND json_extract(r.doc,'$.releaseId')=json_extract(e.doc,'$.baselineReleaseId')))
            """,runId);
        return r!=null;
    }
}

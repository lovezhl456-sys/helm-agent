package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.*;
import static local.modelui.QualityRecovery.*;

final class QualityRepairs {
    private final Quality q;
    private final QualityReplay replay;
    QualityRepairs(Quality q,QualityReplay replay){this.q=q;this.replay=replay;}

    static ObjectNode enqueue(Connection c,ObjectNode b)throws Exception {
        String agent=required(b,"agentId");
        ObjectNode binding=QualityStore.require(c,"bindings",agent);
        String base=b.path("baseReleaseId").asText(binding.path("stableReleaseId").asText());
        var release=QualityStore.require(c,"releases",base);
        if(!agent.equals(release.path("agentId").asText()))throw missing();
        JsonNode ids=b.path("findingIds"), manual=b.path("dependencySelection");
        if(!manual.isMissingNode() && !manual.isObject() && !manual.isArray())throw ApiError.invalid("请选择有效的资源修改。");
        if(ids.size()>50||(!ids.isArray()&&!ids.isMissingNode()))throw ApiError.invalid("请核对问题列表。");
        if(ids.isEmpty()&&manual.isEmpty())throw ApiError.invalid("请选择问题或待升级资源。");
        var policy=QualityPolicy.get(c,agent);
        var task=entity(agent,"repairId",base,"queued");
        task.put("requestedBy",b.path("_actor").asText("inspection"));
        var cases=task.putArray("cases");
        var findings=task.putArray("findingIds");
        Set<String> runs=new LinkedHashSet<>(), keys=new TreeSet<>();
        for(JsonNode id:ids) {
            var finding=QualityStore.require(c,"findings",id.asText());
            if(!agent.equals(finding.path("agentId").asText()))throw missing();
            ArchiveRetention.requireContent(finding);
            if(!Set.of("fail","confirmed").contains(finding.path("status").asText())||
                    "reject".equals(finding.path("reviewStatus").asText()))
                throw new ApiError(409,"FINDING_REVIEW_REQUIRED","该问题尚无有效结论，请先核实证据并完成复核。");
            keys.add(id.asText());
            String run=finding.path("runId").asText("");
            if(!run.isBlank())runs.add(run);
            if(!task.has("inspectionId"))task.set("inspectionId",finding.get("inspectionId"));
        }
        keys.forEach(findings::add);
        if(!keys.isEmpty()){
            String key=digest(findings);
            ObjectNode previous=Db.one(c,"SELECT doc FROM quality_repairs WHERE agent_id=? AND json_extract(doc,'$.issueKey')=?",agent,key);
            if(previous!=null)return (ObjectNode) J.parse(previous.get("doc").asText());
            task.put("issueKey",key);
        }
        for(JsonNode sample:b.path("cases"))runs.add(required(sample,"runId"));
        for(String run:runs) {
            ObjectNode r=QualityStore.require(c,"requests",run);
            if(!agent.equals(r.path("agentId").asText()) || !"online".equals(r.path("trafficSource").asText()))throw missing();
            ArchiveRetention.requireContent(r);
            cases.add(J.obj("runId",run));
        }
        if(cases.isEmpty()){
            var row=Db.one(c,"SELECT id FROM quality_requests WHERE agent_id=? AND state='succeeded' AND json_extract(doc,'$.trafficSource')='online' "+
                    "AND json_extract(doc,'$.contentExpired') IS NULL ORDER BY created_ms DESC,rowid DESC LIMIT 1",agent);
            if(row!=null)cases.add(J.obj("runId",row.get("id")));
        }
        task.put("baseReleaseId",base).put("attempt",1).put("policyRevision",policy.path("revision").asLong());
        task.put("repairMode",section(policy,"repairMode").asText("confirm"));
        task.set("attempts",J.arr());task.set("batchIds",J.arr());
        task.set("evidenceRefs",b.path("evidenceRefs").isArray()?b.get("evidenceRefs"):J.arr());
        if(!manual.isMissingNode())task.set("dependencySelection",manual);
        if(b.hasNonNull("targetStandardVersion"))task.set("targetStandardVersion",b.get("targetStandardVersion"));
        return QualityStore.save(c,"repairs",task);
    }

    ObjectNode decide(Connection c,ObjectNode b)throws Exception {
        ObjectNode task=resource(c,"repairs",b,"repairId");
        QualityStore.check(task,b);
        if(!task.path("status").asText().equals("awaiting_confirmation")
            ||!required(b,"proposalDigest").equals(task.path("proposalDigest").asText()))
            throw conflict("待确认的方案已经变化。");
        String decision=required(b,"decision");
        if(!Set.of("approve","reject").contains(decision))throw ApiError.invalid("请选择批准或驳回。");
        if(decision.equals("approve")) QualityCandidates.verify(c,task);
        task.set("approval",J.obj("decision",decision,"actor",b.path("_actor").asText("desktop"),
            "reason",required(b,"reason"),"proposalDigest",task.get("proposalDigest"),"at",Db.stamp(Db.now())));
        task.put("status",decision.equals("approve")?"building":"rejected");
        task.remove("worker");
        return QualityStore.save(c,"repairs",task);
    }

    ObjectNode retry(Connection c,ObjectNode b)throws Exception {
        ObjectNode task=resource(c,"repairs",b,"repairId");
        QualityStore.check(task,b);
        if(!"failed".equals(task.path("status").asText())||!same(task,b,"failedStep"))
            throw conflict("只能重试原任务失败的步骤。");
        String step=task.path("failedStep").asText();
        task.put("retryReason",required(b,"reason"));
        task.put("attempt",task.path("attempt").asInt()+1);
        if("testing".equals(step)){
            replay.restart(c,task);
            task.put("status","testing");
        }else task.put("status","building".equals(step)?"building":"queued");
        task.remove(List.of("worker","error","failedStep"));
        return QualityStore.save(c,"repairs",task);
    }

    void process(ObjectNode claimed) {
        String id=claimed.path("id").asText();
        if(claimed.path("status").asText().equals("attributing")){
            var diagnosis=QualityAttribution.diagnose(q,claimed);
            ObjectNode proposed=q.db.tx(c->{
                ObjectNode row=QualityStore.require(c,"repairs",id);
                if(!"attributing".equals(row.path("status").asText()))return row;
                row.set("rootCause",diagnosis.path("rootCause"));
                row.set("evidenceRefs",diagnosis.path("evidenceRefs"));
                if(diagnosis.has("_modelReceipt"))row.set("modelReceipt",diagnosis.get("_modelReceipt"));
                if(diagnosis.path("changes").isEmpty()){
                    markFailed(row,"attributing",J.obj("code","EVIDENCE_MISSING","message","证据不足以定位安全的改动，请补充证据。"));
                } else {
                    QualityCandidates.prepare(q,c,row,diagnosis.get("changes"));
                    row.put("status","auto".equals(row.path("repairMode").asText())?"building":"awaiting_confirmation");
                }
                return QualityStore.save(c,"repairs",row);
            });
            if(!proposed.path("status").asText().equals("building"))return;
        }
        q.db.tx(c->{
            ObjectNode row=QualityStore.require(c,"repairs",id);
            if(!"building".equals(row.path("status").asText()))return null;
            if(!row.path("repairMode").asText().equals("auto")
               && (!"approve".equals(row.path("approval").path("decision").asText())
               || !row.path("proposalDigest").equals(row.path("approval").path("proposalDigest"))))
                throw conflict("请确认当前修复方案。");
            var candidate=QualityCandidates.build(q,c,row);
            row.put("status","testing").set("candidateId",candidate.get("candidateId"));
            if(candidate.hasNonNull("knowledgeChangeId"))row.set("knowledgeChangeId",candidate.get("knowledgeChangeId"));
            ObjectNode batch=replay.automatic(c,row,candidate);
            row.withArray("batchIds").add(batch.get("batchId"));
            row.put("lastBatchId",batch.path("batchId").asText());
            row.remove("worker");
            return QualityStore.save(c,"repairs",row);
        });
    }

    static void markFailed(ObjectNode row,String step,JsonNode error){
        row.withArray("attempts").add(J.obj("attempt",row.get("attempt"),"step",step,"error",error,"at",Db.stamp(Db.now())));
        row.put("status","failed").put("failedStep",step).set("error",error);
        row.remove("worker");
    }

    void fail(ObjectNode claimed,Exception failure){
        q.db.tx(c->{
            var row=QualityStore.require(c,"repairs",claimed.path("id").asText());
            String step=row.path("status").asText();
            if(!Set.of("building","attributing").contains(step))return null;
            markFailed(row,step,error(failure));
            return QualityStore.save(c,"repairs",row);
        });
    }
}

package local.modelui.quality.repair;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.util.List;
import java.util.Set;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import local.modelui.quality.data.QualityStore;
import local.modelui.quality.runtime.QualityRuntime;

import static local.modelui.quality.data.RecoveryData.conflict;
import static local.modelui.quality.data.RecoveryData.error;
import static local.modelui.quality.data.RecoveryData.required;
import static local.modelui.quality.data.RecoveryData.resource;
import static local.modelui.quality.data.RecoveryData.same;

public final class QualityRepairs {
    private final QualityRuntime q;
    private final RepairReplay replay;

    public QualityRepairs(QualityRuntime q, RepairReplay replay) {
        this.q = q;
        this.replay = replay;
    }

    public ObjectNode decide(Connection c,ObjectNode b)throws Exception {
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

    public ObjectNode retry(Connection c,ObjectNode b)throws Exception {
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

    public void process(ObjectNode claimed) {
        String id=claimed.path("id").asText();
        if(claimed.path("status").asText().equals("attributing")){
            var diagnosis=QualityAttribution.diagnose(q,claimed);
            ObjectNode proposed=q.db().tx(c->{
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
        q.db().tx(c->{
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

    public static void markFailed(ObjectNode row,String step,JsonNode error){
        row.withArray("attempts").add(J.obj("attempt",row.get("attempt"),"step",step,"error",error,"at",Db.stamp(Db.now())));
        row.put("status","failed").put("failedStep",step).set("error",error);
        row.remove("worker");
    }

    public void fail(ObjectNode claimed,Exception failure){
        q.db().tx(c->{
            var row=QualityStore.require(c,"repairs",claimed.path("id").asText());
            String step=row.path("status").asText();
            if(!Set.of("building","attributing").contains(step))return null;
            markFailed(row,step,error(failure));
            return QualityStore.save(c,"repairs",row);
        });
    }
}

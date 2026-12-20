package local.modelui.quality;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.time.Instant;
import java.util.List;
import java.util.Locale;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import local.modelui.quality.data.QualityStore;
import local.modelui.quality.data.RepairIntake;
import local.modelui.quality.release.QualityGates;
import local.modelui.quality.release.QualityKnowledgeImpact;
import local.modelui.quality.release.QualityKnowledgePublish;
import local.modelui.quality.repair.QualityCandidates;
import local.modelui.quality.repair.QualityRepairs;
import local.modelui.quality.replay.QualityReplay;
import local.modelui.quality.runtime.QualityRuntime;

import static local.modelui.quality.data.RecoveryData.required;
import static local.modelui.quality.data.RecoveryData.resource;
import static local.modelui.quality.data.RecoveryData.same;

/** 修复与回归分开领取任务。所有模型请求都在事务外完成。 */
final class QualityRecovery {
    final QualityRuntime q;
    private final QualityRepairs repairs;
    private final QualityReplay replay;
    final QualityKnowledgePublish knowledge;
    private final String owner = QualityStore.id();

    QualityRecovery(QualityRuntime q) {
        this.q = q;
        knowledge = new QualityKnowledgePublish(q);
        replay = new QualityReplay(q);
        repairs = new QualityRepairs(q, replay);
    }

    ObjectNode handle(int op,ObjectNode b) throws Exception {
        return switch (op) {
            case 18 -> q.db().tx(c -> RepairIntake.enqueue(c,b));
            case 19 -> q.db().read(c -> list(c,"repairs",b,"inspectionId","repairMode"));
            case 20 -> q.db().read(c -> resource(c,"repairs",b,"repairId"));
            case 21 -> q.db().tx(c -> repairs.decide(c,b));
            case 22 -> q.db().tx(c -> repairs.retry(c,b));
            case 23 -> q.db().read(c -> QualityCandidates.view(c,b));
            case 24 -> q.db().tx(c -> replay.create(c,b,false));
            case 25 -> q.db().read(c -> list(c,"batches",b,"candidateId","releaseId"));
            case 26 -> q.db().read(c -> replay.detail(c,b));
            case 27 -> q.db().read(c -> replay.caseDetail(c,b));
            case 28 -> q.db().tx(c -> replay.cancel(c,b));
            case 29 -> q.db().read(c -> QualityKnowledgeImpact.view(c,b));
            case 31 -> q.db().read(c -> QualityGates.view(c,b));
            default -> throw ApiError.invalid("不支持的质量操作。");
        };
    }

    // 本机进程由 Db 独占，进程重启后可重新领取旧进程中断的任务。
    void repair() throws Exception {
        var repair = claim("repairs", "queued", "attributing", "building");
        if (repair != null) {
            try { repairs.process(repair); }
            catch (Exception ex) { repairs.fail(repair,ex); }
        }
    }

    void replay() throws Exception {
        var batch = claim("batches", "queued","running","running");
        if (batch != null) {
            try { replay.run(batch); }
            catch (Exception ex) { replay.fail(batch,ex); }
        }
    }

    private ObjectNode claim(String table, String ready, String busy, String resumed) {
        String sql="SELECT id FROM quality_"+table+" WHERE state=? OR (state IN (?,?) AND "+
            "COALESCE(json_extract(doc,'$.worker'),'')<>?) ORDER BY created_ms,id LIMIT 1";
        if(q.db().read(c->Db.one(c,sql,ready,busy,resumed,owner))==null)return null;
        return q.db().tx(c->{
            // 多个消费者可能同时看见同一条记录，在写事务内重选，避免重复领取或空转。
            JsonNode next=Db.one(c,sql,ready,busy,resumed,owner);
            if(next==null)return null;
            ObjectNode task=QualityStore.require(c,table,next.path("id").asText());
            String status=task.path("status").asText();
            if(ready.equals(status)) task.put("status",busy);
            else if(!(busy.equals(status)||resumed.equals(status)) || owner.equals(task.path("worker").asText())) return null;
            task.put("worker",owner);
            return QualityStore.save(c,table,task);
        });
    }

    private static boolean inRange(String now,ObjectNode b){
        try {
            var time=Instant.parse(now);
            return (!b.hasNonNull("from")|| !time.isBefore(Instant.parse(b.path("from").asText())))
                && (!b.hasNonNull("to") || time.isBefore(Instant.parse(b.path("to").asText())));
        }catch(java.time.format.DateTimeParseException bad){throw ApiError.invalid("时间区间格式无效。");}
    }

    static ObjectNode list(Connection c,String table,ObjectNode b,String... filters) throws SQLException {
        ArrayNode found=J.arr();
        boolean selecting="1".equals(b.path("selection").asText());
        String term=selecting?Checks.keyword(b.path("q").asText("")).toLowerCase(Locale.ROOT):"";
        // 保留原候选选择器入口。整份草稿候选没有关联的故障或修复任务。
        String owner=required(b,"agentId");
        ArrayNode all;
        if(selecting&&table.equals("repairs")){
            all=J.arr();
            for(var r:Db.all(c,"""
                    SELECT doc FROM (
                      SELECT doc,created_ms,id FROM quality_repairs WHERE agent_id=?
                      UNION ALL
                      SELECT doc,created_ms,id FROM quality_changes WHERE agent_id=? AND json_extract(doc,'$.sourceKind') IN ('draft','restore')
                    ) AS picks ORDER BY created_ms,id
                    """,owner,owner))all.add(Checks.decoded(r,"doc"));
        }else all=QualityStore.list(c,table,owner,null);
        for(int i=all.size()-1;i>=0;i--) {
            ObjectNode row=(ObjectNode)all.get(i);
            if(!same(row,b,"status"))continue;
            boolean match=true;
            for(String key:filters)match &= same(row,b,key);
            if(!match)continue;
            String now=row.path("createdAt").asText();
            if(!inRange(now,b))continue;
            if(selecting){
                if(!row.hasNonNull("candidateId"))continue;
                if(table.equals("batches")&&(!row.hasNonNull("gateId")||!row.path("status").asText().equals("completed")||row.hasNonNull("impactId")))continue;
                var compact=J.obj();
                for(String k:List.of("id","agentId","candidateId","repairId","gateId","batchId","createdAt","baseReleaseId","baselineReleaseId","sourceKind","workflowRevision"))
                    if(row.hasNonNull(k))compact.set(k,row.get(k));
                boolean hit=term.isEmpty();
                for(JsonNode field:compact)if(field.asText().toLowerCase(Locale.ROOT).contains(term))hit=true;
                if(hit)found.add(compact);
                continue;
            }
            row.remove(List.of("originalEvidence","worker","caseInputs","targets","standard","policy","selections","knowledgePreview"));
            found.add(row);
        }
        var result=QualityStore.page(found,b);
        if(selecting)result.put("total",found.size());
        return result;
    }
}

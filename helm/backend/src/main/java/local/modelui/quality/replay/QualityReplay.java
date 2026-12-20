package local.modelui.quality.replay;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CancellationException;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import local.modelui.quality.data.PolicySnapshots;
import local.modelui.quality.data.QualityStore;
import local.modelui.quality.data.RecoveryData;
import local.modelui.quality.references.KnowledgeReferences;
import local.modelui.quality.release.QualityDrafts;
import local.modelui.quality.release.QualityGates;
import local.modelui.quality.release.QualityKnowledgeEvidence;
import local.modelui.quality.release.QualityKnowledgeImpact;
import local.modelui.quality.release.QualityVersionProof;
import local.modelui.quality.repair.QualityRepairs;
import local.modelui.quality.repair.RepairReplay;
import local.modelui.quality.runtime.QualityRuntime;
import local.modelui.quality.runtime.RequestEvidence;

import static local.modelui.quality.data.RecoveryData.blocked;
import static local.modelui.quality.data.RecoveryData.conflict;
import static local.modelui.quality.data.RecoveryData.entity;
import static local.modelui.quality.data.RecoveryData.error;
import static local.modelui.quality.data.RecoveryData.missing;
import static local.modelui.quality.data.RecoveryData.required;
import static local.modelui.quality.data.RecoveryData.resource;
import static local.modelui.quality.data.RecoveryData.same;
import static local.modelui.quality.data.RecoveryData.section;
import static local.modelui.quality.data.RecoveryData.stale;

/** 自动回归和手动回归共用同一套冻结、执行、取消及报告路径。 */
public final class QualityReplay implements RepairReplay {
    private static final int SEGMENT_SIZE=100;
    private final QualityRuntime q;
    public QualityReplay(QualityRuntime q){this.q=q;}

    @Override
    public ObjectNode automatic(Connection c,ObjectNode repair,ObjectNode candidate)throws Exception{
        var request=J.obj("agentId",repair.get("agentId"),"candidateId",candidate.get("candidateId"),
                "targetStandardVersion",repair.get("targetStandardVersion"),"baselineReleaseId",repair.get("baseReleaseId"),
                "cases",repair.get("cases"),"impactId",candidate.get("impactId"));
        if(!candidate.hasNonNull("knowledgeChangeId"))return create(c,request,true);
        var change=QualityStore.require(c,"knowledge_changes",candidate.path("knowledgeChangeId").asText());
        ObjectNode main=null;
        for(var ref:change.path("references")){
            String agent=required(ref,"agentId");
            var scope=request.deepCopy();scope.put("agentId",agent).set("baselineReleaseId",ref.get("releaseId"));
            if(!agent.equals(repair.path("agentId").asText()))scope.remove("targetStandardVersion");
            ArrayNode samples=scope.putArray("cases");
            for(var example:change.path("affectedCases"))if(agent.equals(example.path("agentId").asText()))samples.add(example);
            ObjectNode r=create(c,scope,true);
            if(agent.equals(repair.path("agentId").asText())&&ref.path("releaseId").equals(repair.path("baseReleaseId")))main=r;
        }
        if(main==null)throw stale();
        return main;
    }

    public ObjectNode create(Connection c,ObjectNode b,boolean automatic)throws Exception{
        String agent=required(b,"agentId"),cid=required(b,"candidateId"),baseId=required(b,"baselineReleaseId");
        var candidate=RecoveryData.candidate(c,cid);
        var base=QualityStore.require(c,"releases",baseId);
        boolean owner=agent.equals(candidate.path("agentId").asText());
        if(!agent.equals(base.path("agentId").asText()))throw missing();
        var batch=entity(agent,"batchId",cid,"queued");
        batch.put("candidateId",cid).put("baselineReleaseId",baseId).put("automatic",automatic);
        var candidateRelease=owner?QualityStore.require(c,"releases",required(candidate,"releaseId")):base;
        String changedLibrary="";
        if(candidate.hasNonNull("knowledgeChangeId")){
            var record=QualityStore.require(c,"knowledge_changes",required(candidate,"knowledgeChangeId"));
            changedLibrary=required(record,"libraryId");
            if("published".equals(record.path("status").asText())){
                // 混合变更统一发布知识后，Agent 自有改动需要在新知识上重新回归。
                boolean privateChanges=false;
                for(var edit:candidate.path("changes"))if(!edit.hasNonNull("chunkId"))privateChanges=true;
                if(!owner||!privateChanges||b.hasNonNull("impactId"))
                    throw new ApiError(409,"IMPACT_CHANGED","共享知识已经统一发布，请只回归 Agent 自有改动。");
            }else{
                if(!b.path("impactId").equals(record.path("impactId"))||!"preview".equals(record.path("status").asText()))
                    throw new ApiError(409,"IMPACT_CHANGED","请使用待发布知识的当前影响范围。");
                if(!record.hasNonNull("fromRevision"))throw new ApiError(409,"IMPACT_CHANGED","旧预览缺少切片修订证据，请重新创建知识变更。");
                boolean included=false;
                for(var ref:record.path("references"))if(agent.equals(ref.path("agentId").asText())&&baseId.equals(ref.path("releaseId").asText()))included=true;
                if(!included)throw missing();
                // 基线与预览固定同一发布物，仅替换待发内容。每个实际版本单独建批和准入。
                candidateRelease=base;
                var impact=QualityKnowledgeImpact.report(c,required(record,"id"),agent,baseId);
                batch.set("parentId",impact.get("referenceId"));
                ObjectNode preview=record.deepCopy();
                preview.remove(List.of("references","affectedCases","missingEvidence","changedRows"));
                batch.set("knowledgePreview",preview);batch.set("impactId",record.get("impactId"));
            }
        }else if(!owner||b.hasNonNull("impactId"))throw missing();
        if(!batch.has("impactId")&&!baseId.equals(candidate.path("baseReleaseId").asText()))throw stale();
        batch.set("releaseId",candidateRelease.get("releaseId"));
        var standard=PolicySnapshots.standard(c,agent,b.path("targetStandardVersion").asText(""));
        if(standard==null&&!automatic)throw ApiError.invalid("请选择已发布的业务评测标准。");
        var gaps=batch.putArray("gaps");
        if(standard==null){gaps.add("当前 Agent 缺少审核生效的评测标准。");standard=J.obj("items",J.arr());}
        batch.set("targetStandardVersion",standard.get("standardVersion"));batch.set("standard",standard);
        var policy=PolicySnapshots.get(c,agent);
        batch.set("policy",policy);batch.set("targets",section(policy,"replayTargets"));
        batch.put("knowledgeDigest",KnowledgeReferences.librariesDigest(c,base.path("graph"),candidateRelease.path("graph")));
        QualityVersionProof.pin(batch,base,candidateRelease);
        var vars=batch.putArray("selectedNodes");
        var ids=new LinkedHashSet<String>();
        if(QualityDrafts.fullSnapshot(candidate)){
            // 强制重跑发生变化的节点，避免同参旧回执掩盖资源变更。
            for(var change:candidate.path("changes")){
                String node=change.path("nodeId").asText();
                if(!node.isBlank())ids.add(node);
            }
        }
        if(automatic&&owner&&!batch.has("impactId"))for(var change:candidate.path("changes")){
            String kind=change.path("objectKind").asText();
            if(kind.equals("intentEdge")||kind.equals("ruleEdge"))ids.add("intent");
            if(!kind.equals("workflow")||!change.path("fieldPath").asText().equals("workflowRevision"))
                ids.add(change.path("nodeId").asText());
            else for(var n:candidateRelease.path("graph").path("nodes"))
                if(change.path("resourceId").equals(n.path("config").path("origin").get("workflowId")))ids.add(n.path("id").asText());
        }
        if(!automatic)for(var entry:b.path("selectedNodes")){
            String id=QualityReplayMatcher.nodeId(entry);
            if(id.isBlank())throw ApiError.invalid("请选择正确的实验节点。");
            JsonNode node=RecoveryData.node(candidateRelease.path("graph"),id);
            if(node==null)node=RecoveryData.node(base.path("graph"),id);
            if(node==null)throw ApiError.invalid("实验节点不存在。").node(id);
            if(entry.hasNonNull("workflowId")&&!entry.path("workflowId").equals(base.path("workflowId"))
                    &&!entry.path("workflowId").equals(node.path("config").path("origin").path("workflowId")))throw missing();
            ids.add(id);
        }
        // 知识发布后的私有补丁回归也要读取刚生效的内容，不能复用旧知识的命中。
        if(!changedLibrary.isBlank())for(var release:List.of(base,candidateRelease))
            for(var node:release.path("graph").path("nodes"))
                if(KnowledgeReferences.uses(node.path("config"),changedLibrary))ids.add(node.path("id").asText());
        for(var id:ids)vars.add(J.obj("nodePath",J.arr(id),"workflowId",base.get("workflowId")));
        var inputs=b.path("cases");
        boolean impactBatch=automatic&&batch.has("impactId");
        if(!inputs.isArray()||(!impactBatch&&inputs.size()>1000)||inputs.isEmpty()&&!automatic)
            throw ApiError.invalid("请选择 1 至 1000 条回归样本。");
        Set<String> unique=new HashSet<>();
        var cases=batch.putArray("cases");
        for(JsonNode sample:inputs){
            String run=sample.isTextual()?sample.asText():sample.path("runId").asText("");
            String sampleRef=sample.path("sampleRef").asText("");
            String purpose="supplemental";
            if(!run.isEmpty()){
                var r=QualityStore.require(c,"requests",run);
                if(!agent.equals(r.path("agentId").asText())||!"online".equals(r.path("trafficSource").asText()))throw missing();
                purpose=r.path("trafficPurpose").asText("unspecified");
                RecoveryData.requireContent(r);
                if(!Set.of("succeeded","failed","cancelled").contains(r.path("status").asText()))throw conflict("原请求尚未结束。");
                if(!sampleRef.isBlank())throw ApiError.invalid("请选择历史请求或隔离样本之一。");
            }else{
                var questions=batch.path("knowledgePreview").path("knowledgeQuestions");
                if(!batch.has("impactId")||!questions.hasNonNull(sampleRef))throw missing();
            }
            if(!unique.add(run+"#"+sampleRef))continue;
            var caseId=QualityStore.id();
            ObjectNode entry=J.obj("id",caseId,"caseId",caseId,"originalRunId",run,"sampleRef",sampleRef,"status","queued");
            entry.put("trafficPurpose",purpose);
            cases.add(entry);
            var receipts=QualityScoring.receipts(c,agent,run);
            for(String side:List.of("baseline","candidate")){
                ObjectNode item=entity(agent,"sideId",batch.path("id").asText(),"queued");
                item.put("side",side).put("caseId",caseId).put("originalRunId",run).put("sampleRef",sampleRef);
                if(!receipts.isEmpty())item.set("originalOutcomes",receipts);
                item.set("releaseId",side.equals("baseline")?base.get("releaseId"):candidateRelease.get("releaseId"));
                QualityStore.save(c,"cases",item);
            }
        }
        if(cases.isEmpty())gaps.add("没有可用历史请求，请补充样本。");
        batch.put("acceptedCount",cases.size()).put("completedCount",0);
        if(impactBatch)batch.put("segmentSize",SEGMENT_SIZE).put("segmentCount",(cases.size()+SEGMENT_SIZE-1)/SEGMENT_SIZE);
        candidate.withArray("batchIds").add(batch.path("id").asText());
        QualityStore.save(c,"changes",candidate);
        QualityStore.save(c,"batches",batch);
        return publicBatch(batch);
    }

    private static ObjectNode publicBatch(ObjectNode value){
        ObjectNode row=value.deepCopy();
        row.remove(List.of("worker","standard","policy","targets","knowledgePreview"));
        return row;
    }
    public ObjectNode detail(Connection c,ObjectNode b)throws SQLException{
        var row=publicBatch(resource(c,"batches",b,"batchId"));
        var filtered=J.arr();
        for(var x:row.path("cases"))if(same(x,b,"status")&&(!b.hasNonNull("itemId")||x.path("items").has(b.path("itemId").asText())))filtered.add(x);
        var page=QualityStore.page(filtered,b);row.set("cases",page.get("items"));row.set("nextCursor",page.get("nextCursor"));
        return row;
    }
    public ObjectNode caseDetail(Connection c,ObjectNode b)throws SQLException{
        var batch=resource(c,"batches",b,"batchId");
        String id=required(b,"caseId");
        var data=J.obj("caseId",id,"batchId",batch.get("id"));
        var combined=data.putArray("decisions");var scores=data.putArray("scores");
        var rows=Db.all(c,"SELECT doc FROM quality_cases WHERE parent_id=? AND json_extract(doc,'$.caseId')=?",batch.path("id").asText(),id);
        if(rows.size()!=2)throw missing();
        for(var row:rows){
            ObjectNode side=(ObjectNode)Checks.decoded(row,"doc");data.set("originalRunId",side.get("originalRunId"));
            var log=side.putArray("decisions");
            for(var e:QualityStore.list(c,"decisions",null,side.path("id").asText()))if(same(e,b,"callId")){combined.add(e);log.add(e);}
            for(var s:side.path("scores"))scores.add(s);
            data.set(side.path("side").asText(),side);
        }
        var page=QualityStore.page(combined,b);
        data.set("decisions",page.get("items"));data.set("nextCursor",page.get("nextCursor"));
        data.set("evidenceRefs",J.arr(data.get("originalRunId")));
        return data;
    }

    public ObjectNode cancel(Connection c,ObjectNode b)throws SQLException{
        var batch=resource(c,"batches",b,"batchId");
        QualityStore.check(batch,b);
        if(!Set.of("queued","running").contains(batch.path("status").asText()))throw conflict("回归批次已经结束。");
        batch.put("status","cancelled").put("cancelReason",required(b,"reason"));batch.remove("worker");
        for(var x:batch.path("cases"))if(!"completed".equals(x.path("status").asText()))((ObjectNode)x).put("status","cancelled");
        for(var row:QualityStore.list(c,"cases",required(batch,"agentId"),required(batch,"id")))
            if(!"completed".equals(row.path("status").asText()))QualityStore.save(c,"cases",((ObjectNode)row).put("status","cancelled"));
        if(batch.path("automatic").asBoolean())finishRepair(c,batch,"cancelled");
        return publicBatch(QualityStore.save(c,"batches",batch));
    }

    @Override
    public void restart(Connection c,ObjectNode repair)throws SQLException{
        var row=QualityStore.require(c,"batches",required(repair,"lastBatchId"));
        if(!"failed".equals(row.path("status").asText()))throw conflict("该批次无法重试。");
        row.put("status","queued");row.remove(List.of("error","worker"));QualityStore.save(c,"batches",row);
    }

    private void evaluate(ObjectNode batch,ObjectNode side) {
        var release=q.db().read(c->QualityStore.require(c,"releases",required(side,"releaseId")));
        var ctx=new QualityReplayMatcher(q,batch,side,prior(batch,side),release);
        ctx.check();
        side.setAll(new QualityReplayExecutor(ctx).execute(release));
        side.put("status","completed");
        QualityScoring.assess(ctx,side);
        q.db().tx(c->{
            if(Db.one(c,"SELECT 1 FROM quality_batches WHERE id=? AND state='running'",required(batch,"id"))==null)
                throw new CancellationException();
            RecoveryData.requireContent(QualityStore.require(c,"cases",required(side,"id")));
            return QualityStore.save(c,"cases",side);
        });
    }

    private void progress(String batchId,List<JsonNode> finished,int segments) {
        q.db().tx(c->{
            var latest=QualityStore.require(c,"batches",batchId);
            if(!"running".equals(latest.path("status").asText()))throw new CancellationException();
            Map<String,ObjectNode> entries=new HashMap<>();
            for(var x:latest.path("cases"))entries.put(required(x,"caseId"),(ObjectNode)x);
            for(var side:finished){
                var entry=entries.get(required(side,"caseId"));
                if(entry==null)throw missing();
                if("completed".equals(entry.path("status").asText()))continue;
                if("candidate".equals(side.path("side").asText())){
                    entry.put("status","completed");
                    latest.put("completedCount",latest.path("completedCount").asInt()+1);
                    var items=entry.putObject("items");
                    for(var s:side.path("scores"))items.set(s.path("itemId").asText(),s.get("status"));
                }else entry.put("status","running");
            }
            if(latest.has("segmentCount"))latest.put("completedSegments",segments);
            return QualityStore.save(c,"batches",latest);
        });
    }

    // 每个版本共用一份冻结策略、一个准入分母。逐侧落盘，重启时仅补齐未完成的执行。
    private ArrayNode executeSegments(ObjectNode batch) {
        String batchId=required(batch,"id");
        boolean knowledge=batch.hasNonNull("impactId");
        int segmentSize=batch.path("segmentSize").asInt(SEGMENT_SIZE);
        var summaries=J.arr();
        Set<String> baseline=new HashSet<>(),candidate=new HashSet<>();
        long cursor=0;
        int segments=0;
        while(true){
            long after=cursor;
            var page=q.db().read(c->Db.all(c,"""
                SELECT rowid AS pos,doc FROM quality_cases
                WHERE parent_id=? AND rowid>? ORDER BY rowid LIMIT ?
                """,batchId,after,2*segmentSize));
            if(page.isEmpty())break;
            List<JsonNode> completed=new ArrayList<>();
            for(var row:page){
                cursor=row.path("pos").asLong();
                var side=(ObjectNode)Checks.decoded(row,"doc");
                String caseId=required(side,"caseId");
                if("candidate".equals(required(side,"side")))candidate.add(caseId);
                else baseline.add(caseId);
                if(!"completed".equals(side.path("status").asText()))evaluate(batch,side);
                if(knowledge){
                    // 只保留变更库最终送往下游的命中。单库命中仍可能被全局 topK 挤出。
                    QualityKnowledgeEvidence.compact(side,required(batch.path("knowledgePreview"),"libraryId"));
                    side.remove(List.of("steps","outputs","evaluationReceipt"));
                    completed.add(side);
                }else progress(batchId,List.of(side),0);
                summaries.add(side);
            }
            if(knowledge)progress(batchId,completed,++segments);
        }
        if(!baseline.equals(candidate)||baseline.size()!=batch.path("acceptedCount").asInt()
                ||summaries.size()!=2*baseline.size())throw blocked("回归样本缺少基线或候选执行记录。");
        return summaries;
    }

    public void run(ObjectNode batch) {
        var sides=executeSegments(batch);
        q.db().tx(c->{
            var latest=QualityStore.require(c,"batches",required(batch,"id"));
            if(!"running".equals(latest.path("status").asText()))return null;
            var gate=QualityGates.create(c,latest,sides);
            latest.set("gateId",gate.get("id"));latest.set("gateDecision",gate.get("decision"));
            latest.set("summary",J.obj("checks",gate.get("checks"),"baseline",gate.get("baseline"),"candidate",gate.get("checks"),
                "changeCoverage",gate.get("changeCoverage"),"reportDigest",gate.get("reportDigest")));
            latest.put("status","completed");latest.remove("worker");
            if(latest.path("automatic").asBoolean())finishRepair(c,latest,"completed");
            return QualityStore.save(c,"batches",latest);
        });
    }

    private ObjectNode prior(ObjectNode batch,JsonNode side){
        String id=side.path("originalRunId").asText();
        if(!id.isBlank())return q.db().read(c->{
            var detail=RequestEvidence.detail(c,id);
            RecoveryData.requireContent((ObjectNode)detail.get("request"));
            return detail;
        });
        var change=batch.path("knowledgePreview");
        String query=required(change.path("knowledgeQuestions"),required(side,"sampleRef"));
        return J.obj("request",J.obj("input",query,"conversation",J.arr()),"calls",J.arr(),"steps",J.arr());
    }
    private void finishRepair(Connection c,ObjectNode batch,String status)throws SQLException{
        var cand=RecoveryData.candidate(c,required(batch,"candidateId"));
        var repair=QualityStore.require(c,"repairs",required(cand,"repairId"));
        if(!batch.path("id").equals(repair.get("lastBatchId")))return;
        if("failed".equals(status))QualityRepairs.markFailed(repair,"testing",batch.path("error"));
        else repair.put("status",status).set("gateId",batch.get("gateId"));
        QualityStore.save(c,"repairs",repair);
    }
    public void fail(ObjectNode batch,Exception ex){
        if(ex instanceof CancellationException)return;
        q.db().tx(c->{
            var latest=QualityStore.require(c,"batches",required(batch,"id"));
            if(!"running".equals(latest.path("status").asText()))return null;
            latest.put("status","failed").set("error",error(ex));latest.remove("worker");
            if(latest.path("automatic").asBoolean())finishRepair(c,latest,"failed");
            return QualityStore.save(c,"batches",latest);
        });
    }
}

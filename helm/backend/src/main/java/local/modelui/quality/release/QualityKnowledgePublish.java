package local.modelui.quality.release;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.knowledge.Knowledge;
import local.modelui.knowledge.KnowledgeBatch;
import local.modelui.knowledge.KnowledgeSearch;
import local.modelui.persistence.Db;
import local.modelui.quality.data.QualityStore;
import local.modelui.quality.references.KnowledgeReferences;
import local.modelui.quality.runtime.QualityRuntime;

import static local.modelui.quality.data.RecoveryData.blocked;
import static local.modelui.quality.data.RecoveryData.conflict;
import static local.modelui.quality.data.RecoveryData.required;
import static local.modelui.quality.data.RecoveryData.stale;

public final class QualityKnowledgePublish {
    private final QualityRuntime q;
    public QualityKnowledgePublish(QualityRuntime q){this.q=q;}
    private record Review(ObjectNode record,JsonNode references){}
    public record Prepared(String digest,Map<String,String> vectors){}
    public Prepared prepare(ObjectNode body,String command,boolean member){
        var texts=q.db().read(c->{
            if(member)TeamAccess.checkQuality(c,30,body);
            if(QualityStore.get(c,"commands",command)!=null)return null;
            var record=review(c,body).record;
            var changed=new TreeMap<String,String>();
            if(record.path("tableImport").asBoolean()){
                var batch=KnowledgeBatch.resolve(c,required(record,"libraryId"),record.path("after"));
                for(var ch:batch.changes())if(ch.after()!=null)changed.put(ch.id(),required(ch.after(),"searchText"));
            }else if(record.path("after").path("active").asBoolean(true)){
                changed.put(required(record,"chunkId"),required(record.path("after"),"searchText"));
            }
            return changed;
        });
        if(texts==null)return null;
        var vectors=q.knowledge().precompute(texts);
        return new Prepared(required(body,"impactDigest"),vectors);
    }

    private Review review(Connection c,ObjectNode b)throws SQLException{
        String key=required(b,"knowledgeChangeId");
        var record=QualityStore.require(c,"knowledge_changes",key);
        QualityStore.check(record,b);
        if(!"preview".equals(record.path("status").asText()))throw conflict("知识变更已处理。");
        String library=required(record,"libraryId");
        var references=KnowledgeReferences.references(c, library);
        if(!KnowledgeReferences.visible(references) || !KnowledgeReferences.visible(record.path("references"))) {
            throw TeamAccess.denied();
        }
        String fingerprint=QualityKnowledgeImpact.fingerprint(c,record,references);
        if(!fingerprint.equals(required(b,"impactDigest"))||!fingerprint.equals(record.path("impactDigest").asText())
            ||!required(b,"impactId").equals(record.path("impactId").asText()))
            throw new ApiError(409,"IMPACT_CHANGED","引用范围或知识摘要发生变化，请重新生成预览与报告。");
        var submitted=new HashSet<String>();
        for(var id:b.path("batchIds"))submitted.add(id.asText());
        if(submitted.size()!=references.size()||references.isEmpty())throw blocked("请提供全部引用方的有效报告。");
        for(var ref:references){
            var impact=QualityKnowledgeImpact.report(c,key,required(ref,"agentId"),required(ref,"releaseId"));
            if(!submitted.remove(impact.path("batchId").asText()))throw blocked("未提供该引用方最近完成的回归。");
            var batch=QualityStore.require(c,"batches",required(impact,"batchId"));
            var gate=QualityStore.require(c,"gates",required(batch,"gateId"));
            if(!batch.path("candidateId").equals(record.path("candidateId"))
                ||!batch.path("impactId").equals(record.path("impactId"))
                ||!batch.path("agentId").equals(ref.path("agentId"))
                ||!batch.path("baselineReleaseId").equals(ref.path("releaseId"))
                ||!batch.path("releaseId").equals(ref.path("releaseId"))
                ||!batch.path("knowledgePreview").path("impactDigest").equals(record.path("impactDigest"))
                ||!impact.path("gateId").equals(gate.path("id"))||!gate.path("batchId").equals(batch.path("id"))
                ||!impact.path("evidenceDigest").equals(gate.path("knowledgeEvidenceDigest"))
                ||!"pass".equals(impact.path("status").asText())
                ||!"completed".equals(batch.path("status").asText())
                ||!"pass".equals(gate.path("decision").asText())||QualityGates.staleReport(c,gate)
                ||!QualityKnowledgeImpact.pathsVerified(impact,ref))
                throw blocked("引用方尚未完成全部受影响样本的有效对照。");
        }
        required(b,"reason");
        return new Review(record,references);
    }
    public ObjectNode publish(Connection c,ObjectNode b,Prepared prepared)throws SQLException{
        var reviewed=review(c,b);
        var record=reviewed.record;
        var references=reviewed.references;
        if(prepared==null||!prepared.digest.equals(required(record,"impactDigest")))throw stale();
        var vectors=prepared.vectors;
        String library=required(record,"libraryId");
        String reason=required(b,"reason");
        String chunkId=required(record,"chunkId");
        JsonNode changed;
        if(record.path("tableImport").asBoolean()){
            var batch=KnowledgeBatch.resolve(c,library,record.path("after"));
            changed=batch.apply(c,vectors);
        }else{
            ObjectNode data=record.path("after").deepCopy();
            int active=data.remove("active").asBoolean()?1:0;
            String vector=vectors.get(chunkId);
            if(active==1&&vector==null)throw stale();
            String model=vector==null?null:KnowledgeSearch.storageModel(vector);
            if(record.path("newFaq").asBoolean()){
                if(Db.one(c,"SELECT count(*) AS n FROM kb_chunks WHERE library_id=?",library).path("n").asInt()>=Knowledge.MAX_CHUNKS)
                    throw ApiError.invalid("知识库条目数已达上限。");
                Db.exec(c,"INSERT INTO kb_chunks(id,library_id,kind,source,sheet,line,content,revision,active,vector,vector_model) VALUES(?,?,'faq','FAQ','',0,?,1,?,?,?)",chunkId,library,data,active,vector,model);
            }else if(Db.exec(c,"UPDATE kb_chunks SET content=?,active=?,revision=revision+1,vector=?,vector_model=? WHERE id=? AND library_id=? AND revision=?",
                    data,active,vector,model,chunkId,library,record.path("sourceRevision").asLong())!=1)throw stale();
            changed=J.arr(chunkId);
        }
        long published=Db.now();
        // MySQL 目录投影按最后一个绑定值定位知识库，保持资源编号位于末尾。
        if(Db.exec(c,"UPDATE kb_libraries SET revision=revision+1,updated=? WHERE revision=? AND id=?",
                published,record.path("fromRevision").asLong(),library)!=1)throw stale();
        record.put("status","published").put("publishedMs",published).put("publishedAt",Db.stamp(published)).put("reason",reason);
        record.put("actor",b.path("_actor").asText("desktop"));record.set("batchIds",b.path("batchIds"));
        record.set("affectedAgents",references);record.set("changedItems",changed);
        record.remove(List.of("tableQuestions","knowledgeQuestions"));
        return QualityStore.save(c,"knowledge_changes",record);
    }
}

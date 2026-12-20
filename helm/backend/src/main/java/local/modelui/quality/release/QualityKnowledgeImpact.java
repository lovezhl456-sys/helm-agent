package local.modelui.quality.release;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.knowledge.Knowledge;
import local.modelui.knowledge.KnowledgeBatch;
import local.modelui.knowledge.KnowledgeTags;
import local.modelui.knowledge.definition.RecallOptions;
import local.modelui.persistence.Db;
import local.modelui.quality.data.QualityPopulation;
import local.modelui.quality.data.QualityStore;
import local.modelui.quality.references.KnowledgeReferences;

import static local.modelui.quality.data.RecoveryData.blocked;
import static local.modelui.quality.data.RecoveryData.digest;
import static local.modelui.quality.data.RecoveryData.entity;
import static local.modelui.quality.data.RecoveryData.missing;
import static local.modelui.quality.data.RecoveryData.required;
import static local.modelui.quality.data.RecoveryData.same;
import static local.modelui.quality.data.RecoveryData.stale;

/** 按共享知识的引用范围构建变更预览、回归样本和逐版本的覆盖证据。 */
public final class QualityKnowledgeImpact {
    private QualityKnowledgeImpact(){}
    public static ObjectNode chunk(Connection c,String lib,String id)throws SQLException{
        var row=Db.one(c,"SELECT * FROM kb_chunks WHERE library_id=? AND id=?",lib,id);
        if(row==null)throw missing();return row;
    }
    public static ObjectNode edited(JsonNode chunk,JsonNode after){
        if(!after.isObject())throw ApiError.invalid("请提供完整的知识变更。");
        ObjectNode original=(ObjectNode) J.parse(chunk.path("content").asText("{}"));
        var merged=original.deepCopy();merged.setAll((ObjectNode)after);
        if(after.has("active")&&!after.path("active").isBoolean())throw ApiError.invalid("知识条目的启用状态应为布尔值。");
        ObjectNode data;
        if("faq".equals(chunk.path("kind").asText()))data=Knowledge.faq(merged);
        else{
            data=original.deepCopy();
            data.put("searchText",Knowledge.text(merged,"searchText",6000)).put("text",Knowledge.text(merged,"text",6000));
        }
        data.set("tags",RecallOptions.tags(merged.path("tags")));
        data.put("active",merged.path("active").asBoolean(chunk.path("active").asInt(1)==1));
        return data;
    }

    static String fingerprint(Connection c,JsonNode change,JsonNode refs)throws SQLException{
        var record=Db.one(c,"SELECT id,revision FROM kb_libraries WHERE id=?",change.path("libraryId").asText());
        if(record==null)throw stale();
        return digest(J.arr(record,change.path("after"),refs));
    }

    public static ObjectNode create(Connection c,ObjectNode candidate,JsonNode change)throws SQLException{
        String lib=required(change,"resourceId");
        ObjectNode record=entity(required(candidate,"agentId"),"knowledgeChangeId",required(candidate,"candidateId"),"preview");
        record.put("impactId",QualityStore.id()).put("libraryId",lib).set("candidateId",candidate.get("id"));
        var head=Db.one(c,"SELECT revision FROM kb_libraries WHERE id=?",lib);
        if(head==null)throw stale();
        long revision=head.path("revision").asLong();
        record.put("fromRevision",revision).put("toRevision",revision+1);
        for(String key:List.of("chunkId","after","before","sourceRevision","newFaq"))if(change.has(key))record.set(key,change.get(key));
        var affectedIds=new HashSet<String>();
        affectedIds.add(required(change,"chunkId"));
        boolean changedTags=!change.path("before").path("tags").equals(change.path("after").path("tags"));
        ObjectNode questions;
        if(change.path("tableImport").asBoolean()){
            KnowledgeBatch batch=KnowledgeBatch.resolve(c,lib,change.path("after"));
            record.put("tableImport",true).set("changedRows",batch.details());
            questions=batch.questions(required(record,"id"));
            for(var row:batch.changes()){
                affectedIds.add(row.id());
                if(row.before()==null||row.after()==null||!row.before().path("tags").equals(row.after().path("tags")))changedTags=true;
            }
        }else questions=QualityKnowledgeEvidence.questions(record);
        record.set("knowledgeQuestions",questions);
        var refs=KnowledgeReferences.references(c,lib);
        if(refs.isEmpty())throw stale();
        if(change.path("newFaq").asBoolean()){
            boolean applicable=false;
            for(var ref:refs)for(var path:ref.path("paths"))
                if(KnowledgeTags.includesAny(change.path("after").path("tags"),path.path("contentTags")))applicable=true;
            record.put("applicableFaq",applicable);
        }
        var experiments=new LinkedHashSet<String>();
        for(var ref:refs)if(ref.hasNonNull("experimentId"))experiments.add(required(ref,"experimentId"));
        record.set("affectedExperimentIds",J.tree(experiments));
        record.put("impactDigest",fingerprint(c,record,refs));
        var evidence=record.putArray("affectedCases");var gaps=record.putArray("missingEvidence");
        record.set("references",refs);
        // 存量库每个变更、每个 Agent 只有一条 impact。版本各自冻结路径、批次与准入结论。
        Map<String,ObjectNode> owners=new LinkedHashMap<>();
        for(JsonNode ref:refs){
            String agent=required(ref,"agentId"), release=required(ref,"releaseId");
            var stored=owners.computeIfAbsent(agent,x->entity(x,"ownerId",required(record,"id"),"pending"));
            var version=entity(agent,"referenceId",required(stored,"id"),"pending");
            version.put("releaseId",release).set("paths",ref.get("paths"));
            stored.withObject("/versions").set(release,version);
        }
        for(var stored:owners.values()){
            String agent=required(stored,"agentId");
            var cases=stored.putArray("cases");
            var seen=new HashSet<String>();
            String old=change.path("before").path("searchText").asText(""),next=change.path("after").path("searchText").asText("");
            StringBuilder terms=new StringBuilder(old).append(' ').append(next);
            for(var question:questions)terms.append(' ').append(question.asText());
            String searchable=terms.toString().toLowerCase(Locale.ROOT);
            for(var raw:Db.all(c,"""
                    SELECT a.parent_id AS run_id,a.doc FROM quality_calls a
                    JOIN quality_requests r ON r.id=a.parent_id
                    WHERE a.agent_id=? AND json_extract(a.doc,'$.targetId')=?
                    AND %s
                    AND json_extract(a.doc,'$.type')='knowledge' AND r.state='succeeded'
                    ORDER BY a.created_ms DESC,a.rowid DESC
                    """.formatted(QualityPopulation.requests("r")),agent,lib)){
                var call=Checks.decoded(raw,"doc"); String run=raw.path("run_id").asText();
                String query=call.path("input").path("query").asText();
                String reason="";
                for(var hit:call.path("result").path("hits"))if(affectedIds.contains(hit.path("id").asText()))reason="direct_hit";
                if(reason.isBlank()&&call.path("result").path("hits").isEmpty())reason="zero_hit";
                if(reason.isBlank()&&related(query,searchable))reason="similar";
                if(reason.isBlank()&&changedTags)reason="tag_boundary";
                if(reason.isBlank()||!seen.add(run))continue;
                cases.add(J.obj("agentId",agent,"runId",run,"reason",reason));
            }
            if(cases.isEmpty())gaps.add(J.obj("agentId",agent,"reason","未找到关联历史，请补充隔离样本。"));
            for(var e:questions.properties()){
                cases.add(J.obj("agentId",agent,"sampleRef",e.getKey(),"reason","changed_entry"));
            }
            evidence.addAll(cases);
            QualityStore.save(c,"impacts",stored);
        }
        return QualityStore.save(c,"knowledge_changes",record);
    }

    private static ObjectNode owner(Connection c,String id,String agent)throws SQLException{
        var row=Db.one(c,"SELECT doc FROM quality_impacts WHERE parent_id=? AND agent_id=?",id,agent);
        if(row==null)throw blocked("缺少知识引用方，请重新生成影响分析。");
        return (ObjectNode)Checks.decoded(row,"doc");
    }

    private static ObjectNode version(ObjectNode stored,String release){
        // 兼容只有稳定版结果的历史记录。
        if(release.equals(stored.path("releaseId").asText()))return stored;
        if(stored.path("versions").get(release) instanceof ObjectNode result)return result;
        throw blocked("缺少该发布版本的知识回归结果。");
    }

    public static ObjectNode report(Connection c,String id,String agent,String release)throws SQLException{
        return version(owner(c,id,agent),release);
    }

    private static boolean related(String query,String content){
        if(query.isBlank())return false;
        String lower=content;
        String q=query.toLowerCase(Locale.ROOT);
        if(lower.contains(q))return true;
        for(int i=1;i<q.length();i++)if(lower.contains(q.substring(i-1,i+1)))return true;
        return false;
    }

    public static ObjectNode preview(Connection c,JsonNode change)throws SQLException{
        String lib=required(change,"libraryId"),id=required(change,"chunkId");
        if(change.path("tableImport").asBoolean())return KnowledgeBatch.resolve(c,lib,change.path("after")).snapshot(c);
        var snap=Knowledge.snapshot(c,lib);
        ArrayNode rows=snap.withArray("rows");
        for(int i=rows.size()-1;i>=0;i--)if(id.equals(rows.get(i).path("id").asText()))rows.remove(i);
        var value=(ObjectNode)change.path("after").deepCopy();
        if(value.remove("active").asBoolean(true)){
            ObjectNode row=change.path("newFaq").asBoolean()?J.obj("id",id,"source","FAQ","sheet","","line",0,"kind","faq","revision",0):
                chunk(c,lib,id);
            row.remove(List.of("vector","vector_model"));
            row.put("previewChange",true).put("active",1).put("revision",row.path("revision").asLong()+1).put("content",J.json(value));
            rows.add(row);
        }
        snap.put("revision",snap.path("revision").asLong()+1);
        return snap;
    }

    static ObjectNode assess(Connection c,ObjectNode batch,ArrayNode sides)throws SQLException{
        var change=batch.path("knowledgePreview");
        var stored=owner(c,required(change,"id"),required(batch,"agentId"));
        ObjectNode report=version(stored,required(batch,"baselineReleaseId"));
        QualityKnowledgeEvidence.assess(c,batch,sides,stored,report);
        return report;
    }

    static void complete(Connection c,ObjectNode batch,ObjectNode report,ObjectNode gate)throws SQLException{
        var stored=owner(c,required(batch.path("knowledgePreview"),"id"),required(batch,"agentId"));
        ObjectNode result=version(stored,required(batch,"baselineReleaseId"));
        result.setAll(report);
        result.put("status",result.path("previewCovered").asBoolean()?gate.path("decision").asText():"blocked");
        result.set("gateId",gate.get("id"));result.set("batchId",batch.get("id"));result.set("checks",gate.get("checks"));
        QualityStore.save(c,"impacts",stored);
    }

    static boolean pathsVerified(JsonNode report,JsonNode ref){
        if(report.path("evidenceVersion").asInt()!=2||!report.hasNonNull("evidenceDigest")
            ||!report.path("previewCovered").asBoolean()||!report.path("missingCases").isEmpty()
            ||!report.path("missingPaths").isEmpty()||report.path("previews").isEmpty())return false;
        // 旧报告只按库计，不能直接用作逐路径发布授权。
        var verified=new HashSet<String>();
        for(var row:report.path("pathCoverage")){
            if(!row.path("covered").asBoolean()&&!row.path("excluded").asBoolean())return false;
            if(row.path("entries").isEmpty())return false;
            for(var item:row.path("entries"))if(!item.path("covered").asBoolean())return false;
            verified.add(row.path("nodeId").asText());
        }
        if(verified.isEmpty()||verified.size()!=ref.path("paths").size())return false;
        for(var path:ref.path("paths"))if(!verified.contains(path.path("nodeId").asText()))return false;
        return true;
    }

    public static ObjectNode view(Connection c,ObjectNode b)throws SQLException{
        String id=required(b,"knowledgeChangeId");
        ObjectNode knowledge=QualityStore.require(c,"knowledge_changes",id);
        if(!KnowledgeReferences.visible(knowledge.path("references")))throw TeamAccess.denied();
        knowledge.remove(List.of("tableQuestions","knowledgeQuestions"));
        var refs=J.arr();var results=knowledge.putArray("results");var ids=knowledge.putArray("batchIds");
        for(JsonNode ref:knowledge.path("references")){
            if(!same(ref,b,"agentId")) continue;
            String agent=ref.path("agentId").asText();
            refs.add(ref);
            var report=report(c,id,agent,required(ref,"releaseId"));
            if(report.hasNonNull("batchId"))ids.add(report.get("batchId"));
            results.add(report);
        }
        if(!knowledge.path("status").asText().equals("published")){
            var current=KnowledgeReferences.references(c,knowledge.path("libraryId").asText());
            boolean changed=!knowledge.hasNonNull("fromRevision")||!knowledge.path("impactDigest").asText().equals(fingerprint(c,knowledge,current));
            knowledge.put("stale",changed);
            if(changed&&KnowledgeReferences.visible(current))knowledge.set("currentReferences",current);
            else if(changed)knowledge.put("restrictedReferences",true);
        }
        boolean ready=knowledge.path("status").asText().equals("preview")&&!knowledge.path("stale").asBoolean()
            &&!refs.isEmpty()&&ids.size()==knowledge.path("references").size();
        for(var report:results){
            if(!"pass".equals(report.path("status").asText())||!pathsVerified(report,report))ready=false;
            else if(!"published".equals(knowledge.path("status").asText())
                 && QualityGates.staleReport(c,QualityStore.require(c,"gates",required(report,"gateId")))){
                ready=false;((ObjectNode)report).put("stale",true);
            }
        }
        knowledge.put("canPublish",ready).put("referenceCount",knowledge.path("references").size());
        knowledge.set("references",refs);
        return knowledge;
    }
}

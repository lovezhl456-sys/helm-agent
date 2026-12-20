package local.modelui.quality.release;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.knowledge.KnowledgeBatch;
import local.modelui.knowledge.KnowledgeTags;
import local.modelui.knowledge.definition.RecallOptions;
import local.modelui.persistence.Db;
import local.modelui.quality.data.QualityData;

import static local.modelui.quality.data.RecoveryData.digest;
import static local.modelui.quality.data.RecoveryData.required;

/** 逐条核对实际交给下游的检索结果，防止用同库的其他命中替代变更条目。 */
public final class QualityKnowledgeEvidence {
    private QualityKnowledgeEvidence(){}

    private static String question(JsonNode entry){
        if(entry==null)return "";
        String text=entry.path("question").asText(entry.path("searchText").asText("")).strip();
        if(text.length()<=2000)return text;
        return text.substring(0,Character.isHighSurrogate(text.charAt(1999))?1999:2000);
    }

    static ObjectNode questions(JsonNode record){
        String prefix="knowledge:"+required(record,"id");
        String old=question(record.path("before")),next=question(record.path("after"));
        var result=J.obj();
        if(!record.path("after").path("active").asBoolean(true)&&!old.isBlank())next=old;
        if(!old.isBlank()&&!old.equals(next))result.put(prefix+":before",old);
        if(!next.isBlank())result.put(prefix,next);
        return result;
    }

    public static void compact(ObjectNode side,String library){
        var selected=side.putObject("selectedKnowledge");
        for(JsonNode step:side.path("steps")){
            if(!"succeeded".equals(step.path("status").asText())||step.hasNonNull("error")||step.path("carried").asBoolean())continue;
            var output=step.path("output");
            boolean many="recall".equals(step.path("type").asText());
            if(!many&&(!"knowledge".equals(step.path("type").asText())||
                !library.equals(output.path("knowledge").path("libraryId").asText())))continue;
            if(!output.path("hits").isArray())continue;
            var hits=selected.putArray(required(step,"nodeId"));
            for(JsonNode hit:output.path("hits"))
                if(!many||library.equals(hit.path("libraryId").asText()))hits.add(hit);
        }
    }

    private record Entry(String id,long previous,JsonNode before,JsonNode after,String source,String sheet,int oldLine,int newLine,
                         String oldSample,String newSample) {
        boolean applies(boolean changed,JsonNode tags){
            JsonNode data=changed?after:before;
            return data!=null&&data.path("active").asBoolean(true)&&KnowledgeTags.includesAny(data.path("tags"),tags);
        }
        boolean matches(boolean changed,JsonNode hit){
            JsonNode data=changed?after:before;
            return data!=null&&hit.path("revision").asLong()==previous+(changed?1:0)
                &&hit.path("text").equals(data.path("text"))&&hit.path("title").equals(data.path("title"))
                &&hit.path("tags").equals(RecallOptions.tags(data.path("tags")))
                &&source.equals(hit.path("source").asText())&&sheet.equals(hit.path("sheet").asText())
                &&hit.path("line").asInt(-1)==(changed?newLine:oldLine);
        }
    }

    private static List<Entry> entries(Connection c,JsonNode change)throws SQLException{
        String lib=required(change,"libraryId"),prefix="knowledge:"+required(change,"id");
        JsonNode questions=change.path("knowledgeQuestions");
        List<Entry> entries=new ArrayList<>();
        if(change.path("tableImport").asBoolean()){
            var table=KnowledgeBatch.resolve(c,lib,change.path("after"));
            for(var row:table.changes()){
                String sample=prefix+":"+row.id()+":";
                var former=row.former();
                entries.add(new Entry(row.id(),row.oldRevision(),former!=null&&former.path("active").asInt()==1?row.before():null,
                    row.after(),table.source(),table.sheet(),former==null?0:former.path("line").asInt(),row.line(),
                    sample+(questions.has(sample+"before")?"before":"after"),sample+"after"));
            }
        }else{
            String id=required(change,"chunkId");
            boolean fresh=change.path("newFaq").asBoolean();
            var old=fresh?J.obj("source","FAQ","sheet","","line",0):QualityKnowledgeImpact.chunk(c,lib,id);
            entries.add(new Entry(id,change.path("sourceRevision").asLong(),fresh?null:change.path("before"),change.path("after"),
                old.path("source").asText(),old.path("sheet").asText(),old.path("line").asInt(),old.path("line").asInt(),
                questions.has(prefix+":before")?prefix+":before":prefix,prefix));
        }
        return entries;
    }

    private record Pair(JsonNode baseline,JsonNode candidate) {
        boolean sameInput(JsonNode tags){
            return baseline!=null&&candidate!=null&&baseline.path("input").equals(candidate.path("input"))
                &&baseline.path("sampleRef").equals(candidate.path("sampleRef"))
                &&baseline.path("originalRunId").equals(candidate.path("originalRunId"))
                &&baseline.path("input").path("contentTags").equals(tags);
        }
        boolean forQuestion(String sample,JsonNode questions){
            String actual=baseline.path("sampleRef").asText("");
            if(!actual.isEmpty())return actual.equals(sample);
            // 同一问题可能经不同历史会话分流至不同子图，须在该实例上独立验证。
            return questions.hasNonNull(sample)&&questions.path(sample).asText().equals(baseline.path("input").path("query").asText().strip());
        }
    }

    private static JsonNode hit(JsonNode preview,String id){
        for(var item:preview.path("hits"))if(id.equals(item.path("id").asText()))return item;
        return null;
    }

    private static boolean fromLibrary(JsonNode selected,JsonNode raw){
        for(JsonNode item:selected){
            var original=hit(raw,item.path("id").asText(""));
            if(original==null)return false;
            // 预览自增的 LongNode 落库再读可能成为 IntNode，按整数值核对修订和行号。
            for(String key:List.of("revision","line"))
                if(!original.path(key).isIntegralNumber()||!item.path(key).isIntegralNumber()
                    ||original.path(key).asLong()!=item.path(key).asLong())return false;
            for(String key:List.of("text","title","source","sheet","tags"))
                if(!original.path(key).equals(item.path(key)))return false;
        }
        return true;
    }

    private static Map<String,Map<String,Pair>> collect(Connection c,JsonNode batch,JsonNode sides,ArrayNode previews)throws SQLException{
        Map<String,Map<String,Pair>> paths=new LinkedHashMap<>();
        var change=batch.path("knowledgePreview");
        String lib=required(change,"libraryId");
        Map<String,JsonNode> byId=new HashMap<>();
        for(var side:sides)if(!side.hasNonNull("error")&&batch.path("releaseId").equals(side.path("releaseId"))
            &&batch.path("agentId").equals(side.path("agentId"))&&!side.path("selectedKnowledge").isEmpty())byId.put(required(side,"id"),side);
        for(var row:Db.all(c,"""
                SELECT d.doc FROM quality_decisions d JOIN quality_cases s ON s.id=d.parent_id AND s.agent_id=d.agent_id
                WHERE s.parent_id=? AND d.agent_id=? AND d.state='succeeded' AND json_extract(d.doc,'$.type')='knowledge'
                AND json_extract(d.doc,'$.targetId')=? AND json_extract(d.doc,'$.resultSource')='executed'
                ORDER BY d.created_ms,d.rowid
                """,required(batch,"id"),required(batch,"agentId"),lib)){
            JsonNode call=Checks.decoded(row,"doc"),side=byId.get(call.path("parentId").asText());
            if(side==null||!side.path("side").equals(call.path("side")))continue;
            boolean candidate="candidate".equals(required(side,"side"));
            String node=required(call,"nodeId"),caseId=required(side,"caseId");
            JsonNode selected=side.path("selectedKnowledge").path(node),raw=call.path("result"),input=call.path("input");
            if(!selected.isArray()||!raw.path("hits").isArray()||!fromLibrary(selected,raw)
                ||!lib.equals(raw.path("libraryId").asText())||!lib.equals(input.path("libraryId").asText())
                ||!input.path("query").asText().strip().equals(raw.path("query").asText())
                ||raw.path("revision").asLong()!=change.path(candidate?"toRevision":"fromRevision").asLong())continue;
            var preview=J.obj("caseId",caseId,"sampleRef",side.get("sampleRef"),"side",side.get("side"),"nodeId",node,
                "callId",call.get("callId"),"input",input,"hits",selected,"libraryRevision",raw.get("revision"),
                "retrievedCount",raw.path("hits").size(),"originalRunId",side.get("originalRunId"));
            var retrieved=preview.putArray("retrievedIds");
            for(JsonNode item:raw.path("hits"))retrieved.add(item.get("id"));
            previews.add(preview);
            var byCase=paths.computeIfAbsent(node,k->new LinkedHashMap<>());
            Pair prior=byCase.getOrDefault(caseId,new Pair(null,null));
            byCase.put(caseId,candidate?new Pair(prior.baseline,preview):new Pair(preview,prior.candidate));
        }
        return paths;
    }

    private static ObjectNode verify(Entry entry,JsonNode tags,Map<String,Pair> pairs,JsonNode questions){
        boolean before=entry.applies(false,tags),after=entry.applies(true,tags);
        var out=J.obj("chunkId",entry.id,"baselineExpected",before,"candidateExpected",after,
            "beforeRevision",entry.previous,"afterRevision",after?entry.previous+1:null,"excluded",!before&&!after);
        String reason="";
        for(var p:pairs.entrySet()){
            var pair=p.getValue();
            var old=hit(pair.baseline,entry.id);
            var next=hit(pair.candidate,entry.id);
            if(old!=null&&(!before||!entry.matches(false,old))){reason="基线切片的修订、来源、正文或标签不符";break;}
            if(!after&&QualityData.contains(pair.candidate.path("retrievedIds"),entry.id)){
                reason="停用、删除或标签排除后，候选仍然命中该切片";break;
            }
            if(next!=null&&!entry.matches(true,next)){reason="候选切片的修订、来源、正文或标签不符";break;}
            boolean same=before&&after&&entry.oldSample.equals(entry.newSample);
            boolean expectOld=before&&pair.forQuestion(entry.oldSample,questions);
            boolean expectNew=after&&pair.forQuestion(entry.newSample,questions);
            boolean designated=!pair.baseline.path("sampleRef").asText("").isBlank();
            if(designated&&expectOld&&old==null){reason="指定问题未命中原切片，无法核对变更前状态";break;}
            if(designated&&expectNew&&next==null){reason="指定问题的最终检索结果未命中候选切片";break;}
            if(expectOld&&old!=null&&(!same||next!=null))out.put("baselineCaseId",p.getKey());
            if(expectNew&&next!=null&&(!same||old!=null))out.put("candidateCaseId",p.getKey());
        }
        if(reason.isEmpty()&&before&&!out.has("baselineCaseId"))reason="缺少指定问题命中原切片的基线证据";
        if(reason.isEmpty()&&after&&!out.has("candidateCaseId"))reason="缺少指定问题命中候选切片的最终结果";
        out.put("covered",reason.isEmpty());
        return out.put("reason",!reason.isEmpty()?reason:!before&&!after?"两侧均不适用":
            after?"已核对候选切片及修订、来源和正文":"基线已命中，候选已排除");
    }

    static void assess(Connection c,JsonNode batch,JsonNode sides,JsonNode stored,ObjectNode result)throws SQLException{
        JsonNode change=batch.path("knowledgePreview"),questions=change.path("knowledgeQuestions");
        List<Entry> entries=entries(c,change);
        var paths=collect(c,batch,sides,result.putArray("previews"));
        var gaps=result.putArray("missingCases");
        var actual=new HashSet<String>();
        for(var sample:batch.path("cases"))actual.add(sample.path("originalRunId").asText("")+"#"+sample.path("sampleRef").asText(""));
        for(var expected:stored.path("cases")){
            String key=expected.path("runId").asText("")+"#"+expected.path("sampleRef").asText("");
            if(!actual.contains(key))gaps.add(expected);
        }
        var verified=result.putArray("pathCoverage");var missing=result.putArray("missingPaths");
        var paired=new HashSet<String>();
        for(var path:result.path("paths")){
            String node=required(path,"nodeId");
            JsonNode tags=path.path("contentTags").isArray()?path.path("contentTags"):J.arr();
            Map<String,Pair> pairs=paths.getOrDefault(node,new LinkedHashMap<>());
            pairs.values().removeIf(pair->!pair.sameInput(tags));
            paired.addAll(pairs.keySet());
            var row=J.obj("nodeId",node,"workflowId",path.get("workflowId"),"caseIds",J.tree(pairs.keySet()));
            boolean excluded=true;
            String error="";
            var details=row.putArray("entries");
            for(var entry:entries){
                var check=verify(entry,tags,pairs,questions);details.add(check);
                excluded&=check.path("excluded").asBoolean();
                if(!check.path("covered").asBoolean()&&error.isEmpty())error=check.path("reason").asText();
            }
            if(!excluded&&pairs.isEmpty())error="缺少同一样本、相同检索条件下的双侧实际执行";
            boolean valid=error.isEmpty();
            row.put("covered",valid&&!pairs.isEmpty()).put("excluded",excluded);
            row.put("reason",!valid?error:excluded?"变更前后均不满足该路径的内容标签":"已在同一检索实例核对变更切片");
            verified.add(row);if(!valid)missing.add(row);
        }
        for(var sample:batch.path("cases"))if(!sample.path("sampleRef").asText("").isEmpty()&&!paired.contains(required(sample,"caseId")))
            gaps.add(J.obj("sampleRef",sample.get("sampleRef"),"caseId",sample.get("caseId"),"reason","该条目样本缺少同一实例上的两侧检索"));
        if(paired.isEmpty())gaps.add(J.obj("reason","当前引用版本没有有效检索对照"));
        if(change.path("newFaq").asBoolean()&&!change.path("applicableFaq").asBoolean())
            gaps.add(J.obj("chunkId",change.get("chunkId"),"reason","新增 FAQ 在所有引用路径均被排除，无法验证命中"));
        boolean complete=!verified.isEmpty()&&!entries.isEmpty()&&!questions.isEmpty()&&gaps.isEmpty()&&missing.isEmpty();
        result.put("evidenceVersion",2).put("previewCovered",complete);
        result.put("evidenceDigest",digest(J.arr(batch.get("id"),change.get("impactDigest"),result.get("releaseId"),verified,gaps)));
    }
}

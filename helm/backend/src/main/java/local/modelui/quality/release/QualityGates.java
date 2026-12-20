package local.modelui.quality.release;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import local.modelui.quality.data.PolicySnapshots;
import local.modelui.quality.data.QualityPopulation;
import local.modelui.quality.data.QualityStore;
import local.modelui.quality.data.RecoveryData;
import local.modelui.quality.references.KnowledgeReferences;
import local.modelui.quality.retention.ArchiveRetention;

import static local.modelui.quality.data.RecoveryData.blocked;
import static local.modelui.quality.data.RecoveryData.digest;
import static local.modelui.quality.data.RecoveryData.entity;
import static local.modelui.quality.data.RecoveryData.required;
import static local.modelui.quality.data.RecoveryData.resource;
import static local.modelui.quality.data.RecoveryData.same;
import static local.modelui.quality.data.RecoveryData.stale;

/** 仅完成批次可提审。阈值按整数计数比较，展示率最后才四舍五入。 */
public final class QualityGates {
    private QualityGates(){}
    public static ObjectNode require(Connection c,String agentId,String candidateId,String baselineReleaseId,String gateId)throws SQLException{
        var gate=QualityStore.get(c,"gates",gateId);
        if(gate==null||!"pass".equals(gate.path("decision").asText())||
            !agentId.equals(gate.path("agentId").asText())||!candidateId.equals(gate.path("candidateId").asText())||
            !baselineReleaseId.equals(gate.path("baselineReleaseId").asText()))throw blocked("准入报告未通过或与所选候选不匹配。");
        var candidate=RecoveryData.candidate(c,candidateId);
        if(!agentId.equals(candidate.path("agentId").asText())||
            !candidate.path("baseReleaseId").asText().equals(baselineReleaseId)||
            !candidate.path("releaseId").equals(gate.path("releaseId")))throw blocked("候选绑定已经失效。");
        if(!QualityStore.require(c,"bindings",agentId).path("stableReleaseId").asText().equals(baselineReleaseId))throw stale();
        String reason=staleReason(c,gate);
        if(!reason.isBlank())throw blocked(reason);
        if(gate.hasNonNull("impactId"))throw blocked("共享知识变更须统一发布，再按最新内容完成候选回归。");
        return gate;
    }
    private static String evidenceGap(JsonNode gate){
        if(gate.hasNonNull("decisionPurpose")&&!QualityPopulation.PURPOSE.equals(gate.path("decisionPurpose").asText()))
            return "报告的样本用途与当前实例不一致，请重新回归。";
        for(var evidence:gate.path("changeCoverage"))
            if("mcp".equals(evidence.path("objectKind").asText())&&evidence.path("evidenceVersion").asInt()<2)
                return "旧报告缺少 MCP 目标工具、修订和入参证据，请重新生成候选并回归。";
        if(gate.hasNonNull("impactId")&&!gate.hasNonNull("knowledgeEvidenceDigest"))
            return "旧报告缺少逐条切片对照，请重新生成知识变更并回归。";
        return "";
    }
    public static boolean staleReport(Connection c,JsonNode gate)throws SQLException {
        return !staleReason(c,gate).isBlank();
    }
    public static String staleReason(Connection c,JsonNode gate)throws SQLException {
        return staleReason(c,gate,null,null);
    }
    /** 版本目录在同一只读快照内预取本页所需发布物，沿用实际提审的失效判定。 */
    record Review(Map<String,ObjectNode> releases,Set<String> expired,JsonNode standard,JsonNode policy){}
    static String staleReason(Connection c,JsonNode gate,JsonNode batch,Review review)throws SQLException {
        String gap=evidenceGap(gate);
        if(!gap.isEmpty())return gap;
        if(batch==null)batch=QualityStore.require(c,"batches",required(gate,"batchId"));
        if(!"completed".equals(batch.path("status").asText()))return "回归批次未完成。";
        if(!batch.path("id").equals(gate.path("batchId"))||!batch.path("agentId").equals(gate.path("agentId"))
                ||!batch.path("candidateId").equals(gate.path("candidateId"))
                ||!batch.path("baselineReleaseId").equals(gate.path("baselineReleaseId")))
            return "报告与原始回归批次不匹配，请重新回归。";
        if(batch.hasNonNull("gateId")&&!batch.get("gateId").equals(gate.path("gateId")))return "准入报告已被新报告替换。";
        String batchId=batch.path("id").asText();
        if(review==null?ArchiveRetention.expiredBatch(c,batchId):review.expired.contains(batchId))
            return "回归样本已过保存期，请重新评测。";
        if(!gate.hasNonNull("decisionPurpose")&&!QualityPopulation.verifiedLegacy(c,batch))
            return "旧报告存在未标注、用途不符或无法核实的历史样本。请使用来源明确的样本重新回归。";
        if(batch.hasNonNull("impactId")&&(!gate.hasNonNull("knowledgeEvidenceDigest")
                ||!batch.path("releaseId").equals(batch.path("baselineReleaseId"))))
            return "共享知识对照版本或证据无效。";
        String a=required(gate,"agentId");
        var active=review==null?PolicySnapshots.standard(c,a,null):review.standard;
        String changed="业务标准、知识或准入策略已更新，请重新评测。";
        if(active==null||!active.path("standardVersion").equals(gate.path("targetStandardVersion")))return changed;
        var policy=review==null?PolicySnapshots.get(c,a):review.policy;
        if(!batch.path("policy").path("gates").equals(policy.path("gates")))return changed;
        String baseId=required(gate,"baselineReleaseId"),testedId=required(gate,"releaseId");
        var base=review==null?QualityStore.require(c,"releases",baseId):review.releases.get(baseId);
        var tested=review==null?QualityStore.require(c,"releases",testedId):review.releases.get(testedId);
        if(base==null||tested==null||!a.equals(base.path("agentId").asText())||!a.equals(tested.path("agentId").asText()))
            return "找不到对应的发布物，无法复核原准入报告。";
        String issue=QualityVersionProof.issue(base,tested,batch,gate);
        if(!issue.isBlank())return issue;
        return KnowledgeReferences.librariesDigest(c,base.path("graph"),tested.path("graph")).equals(batch.path("knowledgeDigest").asText())?"":changed;
    }
    public static ObjectNode view(Connection c,ObjectNode b)throws SQLException {
        var row=resource(c,"gates",b,"gateId");
        String reason=staleReason(c,row);
        boolean stale=!reason.isBlank();
        if(!row.hasNonNull("decisionPurpose")&&!stale)row.put("sourceNotice","旧报告未记录用途，已按两侧样本及原请求核对。");
        // 签名和来源按完整批次计算，分页和展示顺序都不会让两份不同的样本集看起来一致。
        String batchId=required(row,"batchId");
        var cases=Db.all(c,"""
            SELECT json_extract(doc,'$.originalRunId') AS runId,json_extract(doc,'$.sampleRef') AS sampleRef
            FROM quality_cases WHERE parent_id=? AND json_extract(doc,'$.side')='candidate'
            ORDER BY runId,sampleRef
            """,batchId);
        boolean complete=!cases.isEmpty();
        for(var item:cases)if(item.path("runId").asText("").isBlank()&&item.path("sampleRef").asText("").isBlank())complete=false;
        row.put("sampleCount",cases.size());
        if(complete)row.put("sampleDigest",J.hash(cases));
        var counts=row.putObject("callSources");
        for(var count:Db.all(c,"""
            SELECT json_extract(s.doc,'$.side') AS sideName,json_extract(d.doc,'$.resultSource') AS resultSource,count(*) AS n
            FROM quality_cases s JOIN quality_decisions d ON d.parent_id=s.id AND d.agent_id=s.agent_id
            WHERE s.parent_id=? GROUP BY json_extract(s.doc,'$.side'),json_extract(d.doc,'$.resultSource')
            """,batchId)){
            String side=count.path("sideName").asText(),source=count.path("resultSource").asText("unknown");
            if(side.equals("baseline")||side.equals("candidate"))counts.withObject("/"+side).set(source,count.get("n"));
        }
        row.put("stale",stale).put("valid",!stale);
        if(stale)row.put("reason",reason);
        if(b.hasNonNull("itemId"))for(String key:List.of("checks","baseline","blockingCases")){
            ArrayNode out=J.arr();for(JsonNode it:row.path(key))if(same(it,b,"itemId"))out.add(it);row.set(key,out);
        }
        return row;
    }
    static ObjectNode measure(JsonNode config,int passed,int failed,int unknown,boolean uncovered){
        int seen=passed+failed,total=seen+unknown;
        String mode=config.path("mode").asText("observe");
        var check=J.obj("itemId",config.get("itemId"),"mode",mode,"passed",passed,"failed",failed,
            "unknown",unknown,"applicable",total,"verified",seen,"passBps",seen==0?null:Math.round(10000.0*passed/seen),
            "coverageBps",total==0?null:Math.round(10000.0*seen/total),"thresholds",config);
        var reasons=check.putArray("reasons");
        if(mode.equals("must")){
            if(total==0||unknown>0)reasons.add("必过项缺少证据");
            if(failed>0)reasons.add("必过项存在失败样本");
            if(uncovered)reasons.add("变更位置缺少候选实际执行证据");
        }
        if(mode.equals("threshold")){
            if(config.hasNonNull("minPassBps")&&(seen==0||passed*10000L<config.path("minPassBps").asLong()*seen))
                reasons.add(seen==0?"通过率无法计算":"通过率不足");
            if(config.hasNonNull("minCoverageBps")&&(total==0||seen*10000L<config.path("minCoverageBps").asLong()*total))
                reasons.add(total==0?"覆盖率无法计算":"验证覆盖率不足");
        }
        return check.put("status",mode.equals("observe")?"observe":reasons.isEmpty()?"pass":"blocked");
    }

    public static ObjectNode create(Connection c,ObjectNode batch,ArrayNode sides)throws SQLException{
        var candidate=RecoveryData.candidate(c,required(batch,"candidateId"));
        var gate=entity(required(batch,"agentId"),"gateId",required(batch,"id"),"completed");
        for(var k:List.of("batchId","candidateId","baselineReleaseId","releaseId","targetStandardVersion","impactId","knowledgeDigest",
                "baselineManifestDigest","candidateManifestDigest","targetStandardDigest","gatePolicyDigest"))
            if(batch.has(k))gate.set(k,batch.get(k));
        ObjectNode knowledge=batch.hasNonNull("impactId")?QualityKnowledgeImpact.assess(c,batch,sides):null;
        var covered=coverage(c,batch,sides,candidate,knowledge);gate.set("changeCoverage",covered);
        boolean missing=false;
        for(var item:covered)if(!item.path("covered").asBoolean())missing=true;
        var rules=new LinkedHashMap<String,JsonNode>();
        for(var it:batch.path("standard").path("items"))rules.put(it.path("itemId").asText(),J.obj("itemId",it.get("itemId"),"mode","observe"));
        for(var it:batch.path("policy").path("gates"))rules.put(it.path("itemId").asText(),it);
        var blocking=gate.putArray("blockingCases");
        var evidence=J.arr();
        for(var row:sides)evidence.add(J.obj("caseId",row.get("caseId"),"side",row.get("side"),
                "scores",row.get("scores"),"issues",row.get("scoreIssues")));
        gate.put("scoreDigest",digest(evidence));
        boolean ok=!sides.isEmpty()&&!batch.path("standard").path("items").isEmpty();
        if(missing&&QualityDrafts.fullSnapshot(candidate)){
            ok=false;
            gate.put("reason","候选仍有变更未得到执行证据，请补充覆盖相应路径的样本。");
        }
        if(knowledge!=null){
            gate.set("knowledgeEvidenceDigest",knowledge.get("evidenceDigest"));
            gate.set("knowledgeChangeId",batch.path("knowledgePreview").get("id"));
            if(!knowledge.path("previewCovered").asBoolean()){
                ok=false;
                gate.put("reason","共享知识缺少有效的逐条双侧检索证据。");
                for(String group:List.of("missingCases","missingPaths"))for(var gap:knowledge.path(group)){
                    blocking.add(J.obj("itemId","共享知识","caseId",gap.get("caseId"),"nodeId",gap.get("nodeId"),
                        "reason",gap.path("reason").asText("缺少受影响样本")));
                }
            }
        }
        for(var item:covered)if(!item.path("covered").asBoolean()&&"mcp".equals(item.path("objectKind").asText())){
            ok=false;
            gate.put("reason",item.path("reason").asText());
            blocking.add(J.obj("itemId","MCP · "+item.path("toolName").asText(),"reason",item.get("reason"),"nodeId",item.get("nodeId")));
        }
        for(String side:List.of("baseline","candidate")){
            var checks=gate.putArray(side.equals("candidate")?"checks":"baseline");
            for(var entry:rules.entrySet()){
                int pass=0,fail=0,unknown=0;
                var problems=J.arr();
                for(var s:sides)if(side.equals(s.path("side").asText())){
                    String verdict="unknown",reason="";
                    boolean found=false;
                    for(var score:s.path("scores"))if(entry.getKey().equals(score.path("itemId").asText())){
                        if(found){
                            verdict="unknown";reason="存在未合并的重复评测项，请重新评测。";break;
                        }
                        found=true;verdict=score.path("status").asText();
                        reason=score.path("validationError").asText("");
                    }
                    if(verdict.equals("not_applicable"))continue;
                    if(verdict.equals("pass"))pass++;
                    else{
                        if(verdict.equals("fail"))fail++;else unknown++;
                        problems.add(J.obj("itemId",entry.getKey(),"caseId",s.get("caseId"),"status",verdict,
                                "reason",reason.isEmpty()?(verdict.equals("fail")?"评测项未通过。":"证据待核实。"):reason));
                    }
                    if(s.has("error")&&side.equals("candidate"))ok=false;
                }
                var check=measure(entry.getValue(),pass,fail,unknown,missing);
                checks.add(check);
                if(side.equals("candidate")&&"blocked".equals(check.path("status").asText())){ok=false;blocking.addAll(problems);}
            }
        }
        if(!QualityPopulation.reportable(batch,gate)){
            ok=false;
            String reason=QualityPopulation.SIMULATION?"包含非验收样本，不能进行模拟提审。":"包含验收、影子或未标注样本，仅供复核。请使用业务样本重新回归。";
            gate.put("reason",reason);
            blocking.add(J.obj("itemId","样本来源","reason",reason));
        }
        gate.put("decision",ok?"pass":"blocked");
        gate.put("reportDigest",digest(gate));
        if(knowledge!=null)QualityKnowledgeImpact.complete(c,batch,knowledge,gate);
        return QualityStore.save(c,"gates",gate);
    }
    private static ArrayNode coverage(Connection c,JsonNode batch,ArrayNode cases,JsonNode candidate,JsonNode knowledge)throws SQLException{
        var rows=J.arr();
        ObjectNode release=null;
        for(var change:candidate.path("changes")){
            // 统一发布只改变共享内容，私有补丁在知识发布后的独立批次评估。
            if(change.hasNonNull("chunkId")!=batch.hasNonNull("impactId"))continue;
            var ids=J.arr();var steps=J.arr();
            boolean hit=false;
            String node=change.path("nodeId").asText();
            String kind=change.path("objectKind").asText();
            String field=change.path("fieldPath").asText();
            var row=J.obj("objectKind",kind,"fieldPath",field,"nodeId",node,"edgeId",change.get("edgeId"),
                "resourceId",change.get("resourceId"),"sourceRevision",change.get("sourceRevision"));
            if(QualityDrafts.fullSnapshot(candidate)&&change.path("configurationOnly").asBoolean()){
                row.put("covered",true).put("configurationOnly",true).put("reason","仅展示配置，已纳入冻结清单。");
                rows.add(row);continue;
            }
            if(knowledge!=null){
                boolean complete=knowledge.path("previewCovered").asBoolean();
                row.set("chunkId",change.get("chunkId"));row.set("evidenceDigest",knowledge.get("evidenceDigest"));
                row.put("covered",complete).put("reason",complete?"已核对本引用版本的双侧切片和命中结果":"本引用版本的切片对照不完整");
                for(var preview:knowledge.path("previews"))if("candidate".equals(preview.path("side").asText()))ids.add(preview.get("callId"));
                row.set("callIds",ids);rows.add(row);continue;
            }
            QualityToolEvidence tool=null;
            if("mcp".equals(kind)){
                if(release==null)release=batch.hasNonNull("releaseId")?QualityStore.require(c,"releases",required(batch,"releaseId")):J.obj();
                tool=new QualityToolEvidence(batch,change,release);
            }
            boolean draft=QualityDrafts.fullSnapshot(candidate);
            String side=draft&&change.path("removed").asBoolean()?"baseline":"candidate";
            var expectedLibraries=new HashSet<String>();
            if(draft&&"knowledge".equals(kind)){
                for(var library:change.path("libraryIds"))expectedLibraries.add(library.asText());
                if(change.hasNonNull("resourceId"))expectedLibraries.add(change.get("resourceId").asText());
            }
            for(var s:cases)if(side.equals(s.path("side").asText())){
                // 调用成功后仍可能发生字段校验失败、主动降级或替代输出。只采纳同一侧同一节点完整成功的证据。
                if(draft){
                    boolean succeeded=false;
                    for(var step:s.path("steps"))if(node.equals(step.path("nodeId").asText())){
                        succeeded="succeeded".equals(step.path("status").asText())&&!step.hasNonNull("error")
                                &&!step.path("carried").asBoolean();
                        break;
                    }
                    if(!succeeded)continue;
                }
                if(change.hasNonNull("edgeId")){
                    for(var edge:s.path("edgeIds"))if(edge.equals(change.get("edgeId")))hit=true;
                    continue;
                }
                boolean template="prompt".equals(kind)&&"prompt".equals(change.path("nodeType").asText());
                for(var step:s.path("steps"))if(node.equals(step.path("nodeId").asText())){
                    boolean success="succeeded".equals(step.path("status").asText())&&!step.hasNonNull("error")
                        &&!step.path("carried").asBoolean();
                    if("workflow".equals(kind)&&success)hit=true;
                    if("prompt".equals(kind)&&"template".equals(field)&&"prompt".equals(step.path("type").asText())){
                        template=true;
                        if(success&&step.path("output").path("text").isTextual()&&!step.path("output").path("text").asText().isBlank()){
                            hit=true;steps.add(J.obj("caseId",s.get("caseId"),"nodeId",node,"outputDigest",digest(step.path("output").path("text"))));
                        }
                    }
                }
                if(template||"workflow".equals(kind))continue;
                var calls=QualityStore.list(c,"decisions",batch.path("agentId").asText(),s.path("id").asText());
                if(tool!=null){tool.consider(s,calls);continue;}
                var missingLibraries=new HashSet<>(expectedLibraries);
                var matched=J.arr();
                for(var call:calls){
                    if(!"succeeded".equals(call.path("status").asText())||!call.hasNonNull("callId")
                        ||!Set.of("executed","sandbox","simulated").contains(call.path("resultSource").asText()))continue;
                    String type=call.path("type").asText("");
                    boolean sameTarget=change.path("resourceId").equals(call.path("targetId"));
                    boolean match=node.equals(call.path("nodeId").asText())&&switch(kind){
                            case "persona","prompt" -> "llm".equals(type)&&"executed".equals(call.path("resultSource").asText());
                            case "api" -> "api".equals(type)&&sameTarget;
                            case "python" -> "function".equals(type)&&sameTarget;
                            case "knowledge" -> "knowledge".equals(type)&&(expectedLibraries.isEmpty()
                                ||expectedLibraries.contains(call.path("targetId").asText()));
                            default -> false;
                        };
                    if(match){
                        missingLibraries.remove(call.path("targetId").asText());
                        matched.add(call.get("callId"));
                    }
                }
                if(!matched.isEmpty()&&missingLibraries.isEmpty()){hit=true;ids.addAll(matched);}
            }
            if(tool!=null)row.setAll(tool.result());
            else{
                row.put("covered",hit).set("callIds",ids);
                if(!steps.isEmpty())row.set("stepEvidence",steps);
                row.put("reason",hit?steps.isEmpty()?"已触达":"模板执行成功并产生实际输出":"未执行、缺少有效输出或仅复用历史返回");
            }
            rows.add(row);
        }
        return rows;
    }
}

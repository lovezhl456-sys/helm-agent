package local.modelui.quality.traffic;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Set;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import local.modelui.quality.data.PolicySnapshots;
import local.modelui.quality.data.QualityMetrics;
import local.modelui.quality.data.QualityPopulation;
import local.modelui.quality.data.QualityPromotion;
import local.modelui.quality.data.RepairIntake;

import static local.modelui.quality.data.QualityData.at;
import static local.modelui.quality.data.QualityData.base;
import static local.modelui.quality.data.QualityData.doc;
import static local.modelui.quality.data.QualityData.range;
import static local.modelui.quality.data.QualityData.text;
import static local.modelui.quality.data.QualityStore.get;
import static local.modelui.quality.data.QualityStore.require;
import static local.modelui.quality.data.QualityStore.save;

/** 规则只读取现场记录，动作由已生效的服务端配置确定。 */
public final class QualityRisk {
    private static String keyword(JsonNode condition){
        return condition.isTextual()?condition.asText().strip():text(condition,"keyword");
    }

    public static void validate(JsonNode rule){
        String kind=rule.path("evidenceType").asText("rule");
        JsonNode cond=rule.path("condition");
        if(!cond.isObject()&&!cond.isTextual()&&!cond.isMissingNode()&&!cond.isNull())
            throw ApiError.invalid("风险条件须为关键词或条件对象。");
        if(cond.isObject()){
            for(var it=cond.fieldNames();it.hasNext();){
                String k=it.next();
                if(!Set.of("keyword","minCount","field","operator","value","windowSec").contains(k))
                    throw ApiError.invalid("暂不支持风险条件 "+k+"。");
            }
            if(cond.hasNonNull("keyword")&&!cond.get("keyword").isTextual()
                    ||cond.hasNonNull("field")&&!cond.get("field").isTextual())
                throw ApiError.invalid("关键词和比较字段须为文本。");
        }
        boolean metric=kind.equals("metric"), word=!keyword(cond).isEmpty(), field=!text(cond,"field").isEmpty();
        if(metric){
            if(word||!field||!cond.path("value").isNumber())
                throw ApiError.invalid("指标规则须指定指标和数值，不能使用关键词。");
            range(cond,"windowSec",1,31536000);
        }else{
            if(cond.hasNonNull("windowSec"))throw ApiError.invalid("只有指标支持时间窗口。");
            if(!word&&cond.hasNonNull("minCount"))throw ApiError.invalid("请为最低命中次数填写关键词。");
            if(kind.equals("rule")&&!word&&!field)throw ApiError.invalid("规则至少要有关键词或比较条件。");
        }
        range(cond,"minCount",1,1_000_000);
        if(field!=cond.hasNonNull("value"))throw ApiError.invalid("比较字段与比较值须一起提供。");
        if(field){
            String op=cond.path("operator").asText("eq");
            if(!Set.of("eq","equals","contains","gt","gte","lt","lte").contains(op))
                throw ApiError.invalid("不支持该比较方式。");
            if(!cond.get("value").isValueNode()||Set.of("gt","gte","lt","lte").contains(op)&&!cond.get("value").isNumber())
                throw ApiError.invalid("大小比较须使用数值。");
        }
    }

    // 只计本轮用户原文和最终答复中的非重叠命中，忽略字段名、历史和模型的判断说明。
    private static int occurrences(String text,String term){
        int count=0;
        for(int i=text.indexOf(term);i>=0;i=text.indexOf(term,i+term.length()))count++;
        return count;
    }
    private static boolean wordsMatch(JsonNode condition,JsonNode request){
        String term=keyword(condition);
        if(term.isEmpty())return !condition.hasNonNull("minCount");
        int count=occurrences(text(request,"input"),term);
        for(var reply:request.path("outputs"))count+=occurrences(text(reply,"text"),term);
        return count>=Math.max(1,condition.path("minCount").asInt(1));
    }
    private static boolean modelMatches(JsonNode rule,JsonNode request,JsonNode evidence){
        // 旧策略包含无法执行的组合时，只允许人工复核。
        try{validate(rule);}catch(ApiError invalid){return false;}
        JsonNode cond=rule.path("condition");
        String field=text(cond,"field");
        return wordsMatch(cond,request)&&(field.isEmpty()||compare(at(evidence,field),cond));
    }

    public static ObjectNode matchesRule(JsonNode rule,ObjectNode request,ObjectNode detail){
        JsonNode condition=rule.path("condition");
        String field=text(condition,"field");
        if(keyword(condition).isEmpty()&&field.isEmpty()||!wordsMatch(condition,request))return null;
        if(!field.isBlank()){
            JsonNode v=at(request,field);
            if(v.isMissingNode())v=at(detail,field);
            if(!compare(v,condition))return null;
        }
        return J.obj("itemId",rule.get("itemId"),"status","fail","reason","命中已审核的业务规则",
                "nodeId",rule.get("nodeId"),"severity",rule.get("severity"),
                "evidence",J.obj("condition",condition,"runId",request.get("runId"),"turnId",request.get("turnId")));
    }
    static boolean compare(JsonNode value,JsonNode condition){
        if(value==null||value.isMissingNode()||value.isNull()||!condition.hasNonNull("value"))return false;
        var expected=condition.path("value");
        String op=condition.path("operator").asText("eq");
        if(op.equals("contains"))return !expected.asText().isBlank()&&value.asText().contains(expected.asText());
        if(op.equals("eq")||op.equals("equals"))return value.equals(expected)||value.asText().equals(expected.asText());
        double n=value.asDouble(Double.NaN),limit=expected.asDouble(Double.NaN);
        if(!Double.isFinite(n)||!Double.isFinite(limit))return false;
        return switch(op){case "gte"->n>=limit;case "gt"->n>limit;case "lte"->n<=limit;case "lt"->n<limit;default->false;};
    }
    public static void metrics(Connection c,ObjectNode inspection,ObjectNode request,ObjectNode standard,ObjectNode policy)throws Exception{
        var owner=QualityRiskWindow.scope(request);
        if(owner==null)return;
        String stageId=owner.stage(),expId=owner.experiment();
        var windows=new LinkedHashMap<Long,List<JsonNode>>();
        for(var rule:policy.path("riskRules")){
            if(!"metric".equals(text(rule,"evidenceType"))||!PolicySnapshots.hasItem(standard,text(rule,"itemId")))continue;
            try{validate(rule);}catch(ApiError invalid){continue;}
            windows.computeIfAbsent(rule.path("condition").path("windowSec").asLong(),n->new ArrayList<>()).add(rule);
        }
        if(windows.isEmpty())return;
        var exp=get(c,"experiments",expId);
        if(exp==null||!text(exp,"agentId").equals(text(request,"agentId"))||!text(exp,"currentStageId").equals(stageId)
                ||!Set.of("active","completed").contains(text(exp,"status")))return;
        var stage=require(c,"stages",stageId);
        var definitions=new HashMap<String,JsonNode>();
        for(var candidate:stage.path("metrics"))definitions.put(text(candidate,"metricId"),candidate);
        long now=Db.now();
        for(var window:windows.entrySet()){
            var selected=new LinkedHashMap<String,JsonNode>();
            for(var rule:window.getValue()){
                String key=text(rule.path("condition"),"field");
                JsonNode metric=definitions.get(key);
                if(metric==null&&QualityMetrics.builtin(key))
                    metric=J.obj("metricId",key,"sampleUnit","request","direction",QualityMetrics.direction(key),"minSamplesPerArm",1,"minObservationSec",0);
                if(metric!=null&&QualityMetrics.issue(metric).isEmpty())selected.put(key,metric);
            }
            if(selected.isEmpty())continue;
            var scope=J.obj();
            if(window.getKey()>0)scope.put("from",now-1000L*window.getKey());
            var checks=stage.deepCopy();
            var metrics=checks.putArray("metrics");
            selected.values().forEach(metrics::add);
            var results=new HashMap<String,JsonNode>();
            for(var result:QualityStageRules.report(c,exp,checks,scope,true).path("metrics"))results.put(text(result,"metricId"),result);
            for(var rule:window.getValue()){
                var cond=rule.path("condition");
                String key=text(cond,"field");
                var result=results.get(key);
                if(result==null||result.path("bSamples").asInt()<Math.max(1,cond.path("minCount").asInt(1))||!compare(result.get("b"),cond))continue;
                var issue=J.obj("itemId",rule.get("itemId"),"status","fail","reason","当前阶段的 "+key+" 命中风险阈值",
                        "operationId",stageId+"/"+key,"evidence",J.obj("condition",cond,"metrics",result));
                record(c,inspection,request,standard,policy,issue,"metric");
            }
        }
    }
    public static void record(Connection c,ObjectNode inspection,ObjectNode request,ObjectNode standard,ObjectNode policy,
                       ObjectNode evidence,String type)throws Exception{
        record(c,inspection,request,standard,policy,evidence,type,J.arr());
    }
    public static void recordModel(Connection c,ObjectNode inspection,ObjectNode request,ObjectNode standard,ObjectNode policy,
                            ObjectNode evidence,ArrayNode verified)throws Exception{
        record(c,inspection,request,standard,policy,evidence,"model",verified);
    }
    private static void record(Connection c,ObjectNode inspection,ObjectNode request,ObjectNode standard,ObjectNode policy,
                               ObjectNode evidence,String type,ArrayNode verified)throws Exception{
        if(!QualityPopulation.eligible(request))return;
        String a=text(request,"agentId"),itemId=text(evidence,"itemId"),runId=text(request,"runId");
        String slot=text(evidence,"operationId");
        if(slot.isBlank())slot=runId+"/"+text(evidence,"nodeId");
        String key=J.hash(J.arr(inspection.get("id"),itemId,slot));
        var f=doc(Db.one(c,"SELECT doc FROM quality_findings WHERE agent_id=? AND parent_id=? AND json_extract(doc,'$.issueKey')=?",
                a,text(inspection,"id"),key));
        boolean unknown=!"fail".equals(text(evidence,"status"))
                ||("model".equals(type)&&verified.isEmpty());
        if(f==null){
            f=base(a,text(inspection,"id"),unknown?"unknown":"fail","findingId");
            f.put("issueKey",key).put("inspectionId",text(inspection,"id")).put("runId",runId).put("itemId",itemId)
                    .put("sessionKey",text(inspection,"sessionKey")).put("sessionId",text(inspection,"sessionId"))
                    .put("turnId",text(request,"turnId")).put("releaseId",text(request,"releaseId"))
                    .put("standardVersion",text(standard,"standardVersion")).put("nodeId",text(evidence,"nodeId"))
                    .put("edgeId",text(evidence,"edgeId")).put("severity",evidence.path("severity").asText("warning"))
                    .put("reason",evidence.path("reason").asText(evidence.path("description").asText("需要核实业务处理结果")));
            for(var item:standard.path("items"))if(text(item,"itemId").equals(itemId))f.put("title",text(item,"title"));
            f.set("evidence",evidence.get("evidence"));
            f.set("evidenceRefs","model".equals(type)?verified:
                    J.arr(J.obj("runId",runId,"turnId",request.get("turnId"),"nodeId",evidence.get("nodeId"))));
            f.putArray("actionRecords");f.putArray("observations");
        }
        f.withArray("observations").add(J.obj("evidenceType",type,"observedAt",Db.stamp(Db.now()),"evidence",evidence));
        if(!unknown&&text(f,"status").equals("unknown")){
            f.put("status","fail");
            if(!verified.isEmpty())f.set("evidenceRefs",verified);
        }
        JsonNode matched=null;
        for(var rule:policy.path("riskRules"))
            if(text(rule,"itemId").equals(itemId)&&rule.path("evidenceType").asText("rule").equals(type))matched=rule;
        String action=unknown?"review":matched==null?"alert":text(matched,"action");
        if("model".equals(type)&&matched!=null&&!modelMatches(matched,request,evidence))action="review";
        var assignment=request.path("assignment");
        String experiment=text(assignment,assignment.hasNonNull(QualityPromotion.STABLE)?QualityPromotion.STABLE:"experimentId");
        boolean duplicate=false;
        for(var r:f.path("actionRecords"))
            if(text(r,"action").equals(action)&&text(r,"experimentId").equals(experiment))duplicate=true;
        if(!duplicate&&!text(f,"reviewStatus").equals("reject")){
            var record=J.obj("action",action,"experimentId",experiment,"policyRevision",policy.get("revision"),"at",Db.stamp(Db.now()),"evidenceType",type);
            if(action.equals("review"))f.put("reviewStatus","pending");
            if(action.equals("rollback")){
                var rollback=QualityExperiments.rollback(c,request,f,policy);
                record.put("applied",rollback!=null);
                if(rollback!=null)record.put("rollbackId",text(rollback,"id")).put("experimentId",text(rollback,"experimentId"));
            }
            f.withArray("actionRecords").add(record);f.put("action",action);
        }
        save(c,"findings",f);
        if(!unknown&&!text(f,"reviewStatus").equals("reject"))RepairIntake.onFinding(c,f);
    }
}

package local.modelui.quality.traffic;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import local.modelui.quality.data.PolicySnapshots;
import local.modelui.quality.data.QualityMetrics;
import local.modelui.quality.data.QualityPopulation;
import local.modelui.quality.traffic.QualityStageEvidence.Sample;
import local.modelui.quality.traffic.QualityStageEvidence.Scope;

import static local.modelui.quality.data.QualityData.agent;
import static local.modelui.quality.data.QualityData.conflict;
import static local.modelui.quality.data.QualityData.millis;
import static local.modelui.quality.data.QualityData.range;
import static local.modelui.quality.data.QualityData.required;
import static local.modelui.quality.data.QualityData.text;
import static local.modelui.quality.data.QualityStore.require;

/** 阶段采用创建实验时冻结的阈值。百分比按 0 到 100 表达，相对变化和百分点上限用基点。 */
public final class QualityStageRules {
    static boolean lower(String key){return "lower".equals(QualityMetrics.direction(key));}
    static final String NO_LIMIT="本阶段没有有效决策门槛，仅供观察。调整默认值或追加阶段都不会改变已冻结的条件。如需扩量，请先人工停流，核对准入报告后用新门槛重建实验并逐档提审。";
    private static boolean item(JsonNode metric){return QualityMetrics.source(metric)==QualityMetrics.Source.INSPECTION;}
    private static boolean business(JsonNode m){return QualityMetrics.source(m)==QualityMetrics.Source.OUTCOME;}
    // 仅配置最低样本、时长或覆盖率没有判定质量优劣的能力。覆盖全部可能值的限制也不能作为决策门槛。
    private static boolean decision(JsonNode m){
        boolean latency="latencyMs".equals(text(m,"metricId")),down="lower".equals(text(m,"direction"));
        return valid(m,"absoluteLimit")&&(down?latency||m.path("absoluteLimit").asDouble()<100:m.path("absoluteLimit").asDouble()>0)
            ||valid(m,"minImprovementBps")
            ||!latency&&valid(m,"maxRegressionBps")&&m.path("maxRegressionBps").asDouble()<10000
            ||valid(m,"maxRegressionValue")&&(latency||m.path("maxRegressionValue").asDouble()<100);
    }
    private static boolean valid(JsonNode m,String field){
        var n=m.path(field);
        return n.isNumber()&&Double.isFinite(n.asDouble())&&n.asDouble()>=0;
    }
    private static Set<String> requiredItems(JsonNode rules){
        var required=new LinkedHashSet<String>();
        for(var item:rules)if("must".equals(text(item,"mode"))&&!text(item,"itemId").isBlank())required.add(text(item,"itemId"));
        return required;
    }
    private static boolean must(JsonNode metric,Set<String> required){
        return required.contains(text(metric,"itemId"));
    }
    public static void validateDefaults(JsonNode defaults){
        var data=defaults.isObject()?defaults.path("metrics"):defaults;
        if(!data.isArray())throw ApiError.invalid("请输入阶段指标数组。");
        metrics(data,new LinkedHashMap<>());
    }
    private static void metrics(JsonNode data,Map<String,ObjectNode> rules){
        var seen=new HashSet<String>();
        for(var item:data){
            String key=required(item,"metricId");
            if(!item.isObject()||!seen.add(key))throw ApiError.invalid("同阶段指标标识重复。");
            var m=rules.getOrDefault(key,J.obj("metricId",key,"direction",QualityMetrics.direction(key),
                    "sampleUnit","request","minSamplesPerArm",1,"minObservationSec",0));
            m.setAll((ObjectNode)item);
            // 自定义评测项可使用同名标识，不能用动作或评测项重定义内置指标。
            if(!QualityMetrics.builtin(key)&&text(m,"itemId").isBlank()&&text(m,"actionType").isBlank())m.put("itemId",key);
            String issue=QualityMetrics.issue(m);
            if(!issue.isBlank())throw ApiError.invalid(issue);
            range(m,"minSamplesPerArm",1,1_000_000_000);range(m,"minObservationSec",0,31536000);
            range(m,"minCoverageBps",1,10000);
            for(String field:List.of("absoluteLimit","minImprovementBps","maxRegressionBps","maxRegressionValue")){
                if(m.hasNonNull(field)&&(!m.path(field).isNumber()||m.path(field).asDouble()<0||!Double.isFinite(m.path(field).asDouble())))throw ApiError.invalid("阈值必须为非负数。").at(field);
            }
            if(!"latencyMs".equals(key)&&m.path("absoluteLimit").asDouble()>100)throw ApiError.invalid("比例指标的绝对阈值使用 0 至 100。");
            rules.put(key,m);
        }
    }
    static ObjectNode validate(Connection c,ObjectNode b)throws SQLException{
        String a=agent(c,b);var policy=PolicySnapshots.get(c,a);
        if(b.hasNonNull("policyRevision")&&b.path("policyRevision").asLong()!=policy.path("revision").asLong())
            throw conflict("Agent 的放量策略已更新。");
        String mode=required(b,"routingMode");
        var errors=J.arr();var warnings=J.arr();var result=J.arr();
        if(!Set.of("user_hash","upstream").contains(mode))errors.add("请选择用户 ID 哈希或上游分组。");
        JsonNode stages=b.path("stages");
        if(!stages.isArray()||stages.isEmpty())errors.add("至少需要一个放量阶段。");
        int previous=0;
        var standard=PolicySnapshots.standard(c,a,null);
        JsonNode defaults=policy.path("stageDefaults");
        defaults=defaults.isArray()?defaults:defaults.path("metrics");
        var required=requiredItems(policy.path("gates"));
        for(JsonNode stage:stages){
            if(!stage.path("targetBps").isIntegralNumber()||!stage.path("targetBps").canConvertToInt()
                    ||stage.path("targetBps").asInt()<=previous||stage.path("targetBps").asInt()>10000){
                errors.add("阶段流量须按 1 至 10000 基点严格递增。");continue;
            }
            previous=stage.path("targetBps").asInt();
            var metrics=new LinkedHashMap<String,ObjectNode>();
            try{
                metrics(defaults,metrics);
                if(stage.hasNonNull("metrics")&&!stage.path("metrics").isArray())throw ApiError.invalid("阶段指标须为数组。");
                metrics(stage.path("metrics"),metrics);
                if(metrics.isEmpty()){
                    metrics(J.arr(J.obj("metricId","successRate")),metrics);
                    if(warnings.isEmpty())warnings.add("未配置其他指标，按请求成功率展示并核实双组有效样本。");
                }
            }catch(ApiError error){errors.add(error.getMessage());}
            var cfg=J.arr();
            for(var metric:metrics.values()){
                String metricId=text(metric,"metricId");
                if(!text(metric,"itemId").isBlank()&&(standard==null||!PolicySnapshots.hasItem(standard,text(metric,"itemId"))))
                    errors.add("请为 "+metricId+" 选择已发布的评测项。");
                if(must(metric,required)&&!"higher".equals(text(metric,"direction")))
                    errors.add("必过项 "+metricId+" 的通过率须为越高越好。");
                if(mode.equals("upstream")&&"user".equals(text(metric,"sampleUnit"))){
                    var caps=b.path("upstreamCapabilities");
                    if(!caps.path("userId").asBoolean()&&!caps.path("unitId").asBoolean()&&!caps.path("hasUserId").asBoolean())
                        errors.add("上游只提供组别时无法计算独立用户数，请提供可信去重标识。");
                }
                cfg.add(metric);
            }
            boolean guarded=metrics.values().stream().anyMatch(QualityStageRules::decision);
            for(String item:required)if(metrics.values().stream().noneMatch(m->item.equals(text(m,"itemId"))))
                warnings.add("必过项 "+item+" 将额外核对两组通过率和证据覆盖。");
            if(!guarded)warnings.add("目标 "+previous/100.0+"% 的阶段没有有效决策门槛，生效后仅可观察，不能用于后续扩量。");
            if(result.isEmpty()&&previous==10000)warnings.add("首档即全量，无法观察同期 A/B 对照。请在提审前核实风险和回滚条件。");
            if((!required.isEmpty()||metrics.values().stream().anyMatch(m->item(m)&&decision(m)))
                    &&policy.path("inspection").path("sampleBps").asInt()==0)
                warnings.add("当前未开启随机深检。必过项和参与决策的评测项缺少完整证据或有效随机样本时，不能扩量。");
            result.add(J.obj("targetBps",previous,"metrics",cfg,"position",result.size(),"policyRevision",policy.get("revision"),
                    "requiredItemIds",required,"hasDecisionThreshold",guarded));
        }
        return J.obj("effectiveStages",result,"policyRevision",policy.get("revision"),"errors",errors,"warnings",warnings);
    }

    /** 同一用户或会话的正向指标须全部通过。待定、缺证与已验证三类互斥，结果不受返回顺序影响。 */
    private static final class Bucket {
        final Map<String,Double> values=new HashMap<>();
        final Set<String> pending=new HashSet<>(),unknown=new HashSet<>(),absent=new HashSet<>(),random=new HashSet<>();
        int pendingOperations;
        void mark(String key,Double value,boolean waiting,boolean any){
            if(waiting){
                pending.add(key);values.remove(key);unknown.remove(key);
            }else if(!pending.contains(key)){
                if(value==null){unknown.add(key);values.remove(key);}
                else if(!unknown.contains(key))values.merge(key,value,any?Math::max:Math::min);
            }
            absent.remove(key);
        }
        void absent(String key){
            if(!values.containsKey(key)&&!pending.contains(key)&&!unknown.contains(key))absent.add(key);
        }
        int unknown(){return unknown.size()+absent.size();}
        boolean contains(String unit){return values.containsKey(unit)||pending.contains(unit)||unknown.contains(unit)||absent.contains(unit);}
        int total(){return values.size()+pending.size()+unknown();}
        Double coverage(){return total()==0?null:100.0*values.size()/total();}
        boolean covered(int bps){return total()>0&&10000L*values.size()>=bps*(long)total();}
        long randomCount(){return random.stream().filter(values::containsKey).count();}
        Double number(){return values.isEmpty()?null:values.values().stream().mapToDouble(x->x).average().orElse(0);}
    }
    private static void observe(Bucket group,JsonNode metric,Sample sample){
        String key=text(metric,"metricId"),item=text(metric,"itemId"),business=text(metric,"actionType");
        String index=switch(text(metric,"sampleUnit")){
            case "user" -> sample.user;
            case "session" -> sample.session;
            default -> sample.run;
        };
        boolean ops="operation".equals(text(metric,"sampleUnit"));
        if(index.isBlank()){
            group.mark("missing/"+sample.run,null,false,false);return;
        }
        if(item(metric)){
            boolean failed=false,unknown=false,found=item.isEmpty()?!sample.passed.isEmpty():sample.passed.contains(item);
            for(var f:sample.findings){
                if(!item.isEmpty()&&!f.item().equals(item))continue;
                switch(f.status()){
                    case "unknown","needs_evidence" -> unknown=true;
                    case "rejected" -> {} // 驳回问题不等于已经取得通过证据。
                    case "pass","passed" -> found=true;
                    default -> failed=true;
                }
            }
            if(sample.random)group.random.add(index);
            group.mark(index,failed?Double.valueOf(0):!found||unknown?null:Double.valueOf(100),false,false);
            return;
        }
        if(business(metric)){
            boolean relevant=false;
            for(var outcome:sample.outcomes){
                String action=outcome.action();
                if(!business.isEmpty()&&!action.equals(business))continue;
                if(business.isEmpty()&&key.equals("complaintRate")&&!action.equals("complaint"))continue;
                if(business.isEmpty()&&key.equals("transferRate")&&!action.equals("transfer"))continue;
                String status=outcome.status();
                Double value=switch(status){case "succeeded"->100.0;case "failed"->0.0;default->null;};
                boolean pending="pending".equals(status);
                if(pending)group.pendingOperations++;
                group.mark(ops?outcome.id():index,value,pending,"lower".equals(text(metric,"direction")));
                relevant=true;
            }
            if(!relevant)group.absent(ops?"missing/"+index:index);
            return;
        }
        if(!Set.of("succeeded","failed","cancelled").contains(sample.status)){
            group.mark(index,null,true,false);return;
        }
        Double value;
        if(key.equals("latencyMs"))value=sample.latency<0?null:Double.valueOf(sample.latency);
        else value="succeeded".equals(sample.status)==key.equals("successRate")?100.0:0.0;
        group.mark(index,value,false,lower(key));
    }

    /** 旧阶段按原准入报告追溯必过项，避免新的 Agent 默认设置重写历史规则。 */
    private static Set<String> frozenItems(Connection c,JsonNode exp,JsonNode stage)throws SQLException{
        if(stage.has("requiredItemIds")){
            var items=new LinkedHashSet<String>();
            stage.path("requiredItemIds").forEach(x->items.add(x.asText()));
            return items;
        }
        if(!exp.hasNonNull("gateId"))return Set.of();
        var gate=require(c,"gates",text(exp,"gateId"));
        return requiredItems(gate.path("checks"));
    }
    private static ArrayNode checks(JsonNode stage,Set<String> required){
        var metrics=J.arr();
        var missing=new LinkedHashSet<>(required);
        for(var metric:stage.path("metrics")){
            metrics.add(metric);missing.remove(text(metric,"itemId"));
        }
        for(var item:missing)metrics.add(J.obj("metricId",QualityMetrics.builtin(item)?"item/"+item:item,"itemId",item,"direction","higher","sampleUnit","request",
                "minSamplesPerArm",1,"minObservationSec",0,"implicit",true));
        return metrics;
    }
    /** 按曝光时刻分段。分段只展示实测结果，不能代替新的准入报告，也不能证明某条知识被命中。 */
    private static ArrayNode segments(JsonNode stage,ArrayNode rules,JsonNode filter,long from,long to,List<Sample> a,List<Sample> b){
        record Segment(ArrayNode changes,List<Sample> left,List<Sample> right){
            Segment(){this(J.arr(),new ArrayList<>(),new ArrayList<>());}
        }
        var result=J.arr();
        var groups=new TreeMap<Long,Segment>();
        long start=Math.max(from,stage.path("startedMs").asLong(from));
        long end=Math.min(to,stage.path("endedMs").asLong(Long.MAX_VALUE));
        groups.put(start,new Segment());
        for(var change:stage.path("knowledgeSwitches")){
            long time=change.path("publishedMs").asLong();
            if(time>=start&&time<end)groups.computeIfAbsent(time,k->new Segment()).changes.add(change);
        }
        if(groups.size()<2&&groups.get(start).changes.isEmpty())return result;
        for(var row:a)groups.floorEntry(Math.max(start,row.created)).getValue().left.add(row);
        for(var row:b)groups.floorEntry(Math.max(start,row.created)).getValue().right.add(row);
        for(var entry:groups.entrySet()){
            var segment=entry.getValue();
            Long next=groups.higherKey(entry.getKey());
            if(next==null&&end!=Long.MAX_VALUE)next=end;
            var metrics=J.arr();
            for(var metric:rules){
                if(!text(filter,"metricId").isBlank()&&!text(metric,"metricId").equals(text(filter,"metricId")))continue;
                var left=new Bucket();var right=new Bucket();
                for(var row:segment.left)observe(left,metric,row);
                for(var row:segment.right)observe(right,metric,row);
                metrics.add(J.obj("metricId",metric.get("metricId"),"sampleUnit",metric.get("sampleUnit"),
                        "a",left.number(),"b",right.number(),"aSamples",left.values.size(),"bSamples",right.values.size(),
                        "aCoverage",left.coverage(),"bCoverage",right.coverage(),"pending",left.pending.size()+right.pending.size(),
                        "unknown",left.unknown()+right.unknown()));
            }
            result.add(J.obj("fromMs",entry.getKey(),"toMs",next,"switches",segment.changes,"metrics",metrics,
                    "actualGroups",J.obj("A",segment.left.size(),"B",segment.right.size())));
        }
        return result;
    }
    static ObjectNode report(Connection c,ObjectNode exp,ObjectNode stage,JsonNode filter)throws SQLException{
        return report(c,exp,stage,filter,false);
    }
    static ObjectNode report(Connection c,ObjectNode exp,ObjectNode stage,JsonNode filter,boolean risk)throws SQLException{
        String a=text(exp,"agentId"),stageId=text(stage,"id"),experiment=text(exp,"id");
        // 旧版审批快照不改写。失效配置不能生成虚构的数值，也不能驱动放量或停流。
        String issue=QualityMetrics.frozenIssue(stage);
        if(!issue.isEmpty()){
            var empty=J.arr();
            var unavailable=J.obj("experimentId",experiment,"stageId",stageId,"agentId",a,"decision","hold",
                    "reason",issue,"metricError",issue,"hasDecisionThreshold",false,"metrics",empty,
                    "checks",empty,"items",empty,"targetBps",stage.get("targetBps"));
            unavailable.put("reportDigest",J.hash(unavailable)).put("asOf",Db.stamp(Db.now()));
            return unavailable;
        }
        long from=millis(filter.get("from"),Long.MIN_VALUE),to=millis(filter.get("to"),Long.MAX_VALUE);
        var required=risk?Set.<String>of():frozenItems(c,exp,stage);
        var definitions=checks(stage,required);
        boolean items=false,business=false;
        for(var metric:definitions){
            items|=item(metric);business|=business(metric);
        }
        var scope=new Scope(exp,stage);
        var data=risk?QualityRiskWindow.read(c,scope,from,to,items,business):
                QualityStageEvidence.load(c,scope,from,to,items,business,exp.hasNonNull("gateId"),null);
        var samplesA=new ArrayList<Sample>();var samplesB=new ArrayList<Sample>();
        int excluded=0,monitoring=0;
        for(var sample:data.rows.values()){
            if(sample.created<from||sample.created>=to)continue;
            if(sample.monitoring){
                monitoring++;
                if(!risk)continue;
            }
            String arm=sample.monitoring?"B":sample.arm;
            if(!"A".equals(arm)&&!"B".equals(arm)){excluded++;continue;}
            if(!sample.release.equals(text(exp,arm.equals("B")?"candidateReleaseId":"baselineReleaseId")))continue;
            ("A".equals(arm)?samplesA:samplesB).add(sample);
        }
        long now=Db.now(),started=stage.path("startedMs").asLong(now),stopped=stage.path("endedMs").asLong(now);
        long elapsed=Math.max(0,(stopped-started)/1000L);
        var metrics=J.arr();boolean hold=false,observe=false,guarded=false;
        long remaining=0;int missing=0;
        for(JsonNode metric:definitions){
            if(!text(filter,"metricId").isBlank()&&!text(metric,"metricId").equals(text(filter,"metricId")))continue;
            var groupA=new Bucket();var groupB=new Bucket();
            for(var row:samplesA)observe(groupA,metric,row);
            for(var row:samplesB)observe(groupB,metric,row);
            Double av=groupA.number(),bv=groupB.number();
            boolean must=must(metric,required),limit=decision(metric),gate=must||limit;
            guarded|=limit;
            double sign=!must&&"lower".equals(text(metric,"direction"))?-1:1;
            Double delta=av==null||bv==null?null:(bv-av)*sign;
            Double relative=delta==null||av==0?null:delta*10000/Math.abs(av);
            int minimum=metric.path("minSamplesPerArm").asInt(1);
            int aGap=Math.max(0,minimum-groupA.values.size()),bGap=Math.max(0,minimum-groupB.values.size());
            long wait=Math.max(0,metric.path("minObservationSec").asLong()-elapsed);
            var reasons=J.arr();
            if(!gate)reasons.add("仅展示，未设置有效决策门槛");
            if(!risk&&"user".equals(text(metric,"sampleUnit"))&&
                    (groupA.values.keySet().stream().anyMatch(groupB::contains)||groupB.values.keySet().stream().anyMatch(groupA::contains)))
                reasons.add("两组存在重复用户，请核对分组后再比较");
            if(aGap+bGap>0)reasons.add("有效样本不足");
            if(wait>0)reasons.add("尚未达到最短观察时长");
            if(metric.hasNonNull("minImprovementBps")&&relative==null)reasons.add("相对改善缺少有效对照分母");
            if(!groupA.pending.isEmpty()||!groupB.pending.isEmpty())reasons.add("存在待确认结果，请等待终态后复核");
            int coverage=metric.path("minCoverageBps").asInt(10000);
            boolean lowA=groupA.total()>0&&!groupA.covered(coverage),lowB=groupB.total()>0&&!groupB.covered(coverage);
            if(lowA||lowB)reasons.add((lowA&&lowB?"A、B":lowA?"A":"B")+" 组证据覆盖率不足");
            if(gate&&item(metric)&&(groupA.unknown()>0&&groupA.randomCount()==0||groupB.unknown()>0&&groupB.randomCount()==0))
                reasons.add("评测证据不完整且缺少有效随机深检样本，请核实抽样与证据来源");
            boolean lacking=!reasons.isEmpty()||av==null||bv==null;
            boolean regression=must&&delta!=null&&delta<0;
            if(regression)reasons.insert(0,"必过项通过率低于 A 组");
            if(!lacking){
                if(metric.hasNonNull("absoluteLimit")&&(bv-metric.path("absoluteLimit").asDouble())*sign<-1e-8)reasons.add("绝对值未达标");
                if(metric.hasNonNull("minImprovementBps")&&relative+1e-8<metric.path("minImprovementBps").asDouble())reasons.add("相对改善不足");
                if(metric.hasNonNull("maxRegressionBps")&&delta*100+1e-8< -metric.path("maxRegressionBps").asDouble())reasons.add("退化超过允许的百分点");
                if(metric.hasNonNull("maxRegressionValue")&&delta+1e-8< -metric.path("maxRegressionValue").asDouble())reasons.add("退化超过绝对上限");
            }
            String decision=regression?"hold":lacking?"observe":!reasons.isEmpty()?"hold":limit?"recommend":"pass";
            if(gate){
                observe|=lacking;hold|=decision.equals("hold");
                remaining=Math.max(remaining,wait);missing=Math.max(missing,aGap+bGap);
            }
            var output=((ObjectNode)metric).deepCopy();
            output.set("a",J.tree(av));output.set("b",J.tree(bv));output.set("improvementBps",J.tree(relative));output.set("directionalGap",J.tree(delta));
            output.put("aSamples",groupA.values.size()).put("bSamples",groupB.values.size())
                .put("aMissing",aGap).put("bMissing",bGap).put("missingSamples",aGap+bGap).put("remainingSec",wait)
                .put("pending",groupA.pending.size()+groupB.pending.size()).put("unknown",groupA.unknown()+groupB.unknown())
                .put("aPending",groupA.pending.size()).put("bPending",groupB.pending.size())
                .put("aUnknown",groupA.unknown()).put("bUnknown",groupB.unknown())
                .put("aRandomSamples",groupA.randomCount()).put("bRandomSamples",groupB.randomCount())
                .put("metricRole",must?"must":limit?"decision":"display").put("hasDecisionThreshold",limit)
                .put("effectiveCoverageBps",coverage).put("decision",decision).set("reasons",reasons);
            int counted=groupA.values.size()+groupB.values.size(),denominator=groupA.total()+groupB.total();
            output.set("coverage",denominator==0?null:J.tree(100.0*counted/denominator));
            output.set("aCoverage",J.tree(groupA.coverage()));output.set("bCoverage",J.tree(groupB.coverage()));
            if(!reasons.isEmpty())output.put("reason",reasons.get(0).asText());
            output.put("pendingOperations",groupA.pendingOperations+groupB.pendingOperations);
            metrics.add(output);
        }
        String recommendation=!guarded?"observe":hold?"hold":observe?"observe":"recommend";
        if(Set.of("rolled_back","stopped").contains(text(exp,"status")))recommendation="hold";
        var report=J.obj("experimentId",experiment,"stageId",stageId,"agentId",a,"ruleRevision",stage.get("policyRevision"),
                "decision",recommendation,"metrics",metrics,"excludedCount",excluded,"missingSamples",missing,"hasDecisionThreshold",guarded,
                "remainingSec",remaining,"targetBps",stage.get("targetBps"),"nextStageId",exp.get("nextStageId"));
        if(!guarded)report.put("reason",NO_LIMIT);
        else for(var metric:metrics)if(!"display".equals(text(metric,"metricRole"))&&recommendation.equals(text(metric,"decision"))&&metric.hasNonNull("reason")){
            report.put("reason",text(metric,"metricId")+" · "+text(metric,"reason"));break;
        }
        if(!risk&&stage.has("knowledgeSwitches")){
            var parts=segments(stage,definitions,filter,from,to,samplesA,samplesB);
            if(!parts.isEmpty())report.set("knowledgeSegments",parts);
        }
        if(!risk&&stage.path("gateStale").asBoolean()){
            report.put("gateStale",true).put("decision","hold");
            report.put("reason",report.has("knowledgeSegments")
                    ?"阶段内共享知识已发布，旧报告不能用于扩量。请先人工停流，按新知识回归并用新报告重新提审。"
                    :"原准入依据已过期。请人工停流，核对标准、知识与准入策略，完成回归后重新提审。");
        }
        report.set("actualGroups",J.obj("A",samplesA.size(),"B",samplesB.size()));
        report.put("trafficPurpose",QualityPopulation.PURPOSE);
        report.put("reportDigest",J.hash(report)).put("asOf",Db.stamp(now)).put("elapsedSec",elapsed);
        report.put("monitoringCount",monitoring);
        report.set("checks",metrics);report.set("items",metrics);
        if(!metrics.isEmpty())for(String key:List.of("pending","unknown","coverage","sampleUnit"))report.set(key,metrics.get(0).get(key));
        return report;
    }
}

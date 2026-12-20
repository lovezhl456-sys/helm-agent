package local.modelui.quality.traffic;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.List;
import java.util.Set;
import local.modelui.access.TeamAccess;
import local.modelui.access.TeamService;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import local.modelui.quality.data.QualityMetrics;
import local.modelui.quality.data.QualityPopulation;
import local.modelui.quality.data.QualityPromotion;
import local.modelui.quality.references.KnowledgeReferences;
import local.modelui.quality.release.QualityGates;
import local.modelui.quality.runtime.QualityRuntime;

import static local.modelui.quality.data.QualityData.agent;
import static local.modelui.quality.data.QualityData.base;
import static local.modelui.quality.data.QualityData.conflict;
import static local.modelui.quality.data.QualityData.contains;
import static local.modelui.quality.data.QualityData.decisionReason;
import static local.modelui.quality.data.QualityData.doc;
import static local.modelui.quality.data.QualityData.matches;
import static local.modelui.quality.data.QualityData.millis;
import static local.modelui.quality.data.QualityData.owned;
import static local.modelui.quality.data.QualityData.range;
import static local.modelui.quality.data.QualityData.required;
import static local.modelui.quality.data.QualityData.text;
import static local.modelui.quality.data.QualityStore.check;
import static local.modelui.quality.data.QualityStore.get;
import static local.modelui.quality.data.QualityStore.id;
import static local.modelui.quality.data.QualityStore.list;
import static local.modelui.quality.data.QualityStore.page;
import static local.modelui.quality.data.QualityStore.require;
import static local.modelui.quality.data.QualityStore.save;

/** 首次准入、逐阶段批准和比例生效各有独立证据。状态修订参与停流与迟到回执仲裁。 */
public final class QualityExperiments {
    private final QualityRuntime q;
    public QualityExperiments(QualityRuntime q){this.q=q;}

    public ObjectNode handle(int op,ObjectNode b){
        return switch(op){
            case 32 -> q.db().tx(c->create(c,b));
            case 33,39 -> q.db().read(c->op==33&&"1".equals(text(b,"overview"))?overview(c,agent(c,b)):listRows(c,op,b));
            case 34 -> q.db().read(c->b.hasNonNull("beforeExposureId")
                    ?exposures(c,experiment(c,b),required(b,"beforeExposureId")):display(c,experiment(c,b)));
            case 35 -> q.db().tx(c->submit(c,b));
            case 36 -> q.db().tx(c->decide(c,b));
            case 37 -> q.db().tx(c->receipt(c,b));
            case 40,41 -> q.db().read(c->metrics(c,b,op));
            case 42 -> q.db().read(c->QualityStageRules.validate(c,b));
            case 43 -> q.db().tx(c->stop(c,b));
            case 44 -> q.db().tx(c->append(c,b));
            default -> throw new ApiError(404,"RESOURCE_NOT_FOUND","找不到该实验操作。");
        };
    }
    // 团队权限按当前身份计算，不写入实验、旧审批或幂等回执。
    private static ObjectNode display(Connection c,ObjectNode e)throws SQLException{
        var view=detail(c,e);
        if(TeamAccess.current()==null)return view;
        String agent=text(e,"agentId");
        boolean apply=TeamAccess.allowed("apply","agents",agent);
        view.put("canApply",apply);
        view.put("canAppendStages",view.path("canAppendStages").asBoolean()&&apply);
        String stop=e.path("activeBps").asInt()==0?"withdraw":"stop";
        view.put("canStop",view.path("canStop").asBoolean()&&TeamAccess.allowed(stop,"agents",agent));
        if("pending".equals(view.path("pendingApproval").path("status").asText()))
            view.set("reviewers",TeamService.reviewers(c,view.get("pendingApproval")));
        return view;
    }
    private static ObjectNode experiment(Connection c,JsonNode b)throws SQLException{
        return owned(c,"experiments",required(b,"experimentId"),text(b,"agentId"));
    }
    private static ObjectNode stage(Connection c,JsonNode exp,String stageId)throws SQLException{
        var stage=owned(c,"stages",stageId,text(exp,"agentId"));
        if(!text(exp,"id").equals(text(stage,"parentId")))throw conflict("阶段不属于当前实验。");
        return stage;
    }
    private static ApiError stale(String reason){return new ApiError(409,"APPROVAL_STALE",reason);}
    private static void live(ObjectNode e){
        if(!Set.of("created","active").contains(text(e,"status")))throw new ApiError(409,"EXPERIMENT_STOPPED","实验已停止或已全量发布，请核对当前发布物。");
    }

    private static ObjectNode create(Connection c,ObjectNode body)throws Exception{
        String a=agent(c,body),baseId=required(body,"baselineReleaseId"),candidate=required(body,"candidateId"),
                gateId=required(body,"gateId"),mode=required(body,"routingMode");
        var binding=require(c,"bindings",a);
        if(!baseId.equals(text(binding,"stableReleaseId")))throw stale("基线已变化，请用当前稳定版重新回归。");
        var prior=doc(Db.one(c,"SELECT doc FROM quality_experiments WHERE agent_id=? AND state IN ('active','created')",a));
        if(prior!=null){
            if("active".equals(text(prior,"status"))||baseId.equals(text(prior,"baselineReleaseId"))
                    &&!QualityGates.staleReport(c,require(c,"gates",text(prior,"gateId"))))
                throw conflict("该 Agent 已有正在运行或待批准的实验。");
            invalidate(c,prior,"准入报告已失效");
        }
        ObjectNode gate;
        try{gate=QualityGates.require(c,a,candidate,baseId,gateId);}
        catch(ApiError err){throw new ApiError(409,"GATE_BLOCKED",err.getMessage());}
        if(body.hasNonNull("reportDigest")&&!text(gate,"reportDigest").equals(text(body,"reportDigest")))throw stale("准入报告已发生变化。");
        var release=owned(c,"releases",required(gate,"releaseId"),a);
        if(baseId.equals(text(release,"id"))||!baseId.equals(text(release,"baseReleaseId")))throw stale("候选未从当前稳定版本构建。");
        var checked=QualityStageRules.validate(c,body);
        if(!checked.path("errors").isEmpty())throw new ApiError(422,"METRIC_UNAVAILABLE","请修正阶段配置。").detail("errors",checked.get("errors"));
        var groups=body.path("groupMapping");
        if(!groups.isObject()||groups.isEmpty())groups=J.obj("A","A","B","B");
        for(var group:groups)if(!Set.of("A","B").contains(group.asText()))throw ApiError.invalid("上游组别仅能映射到 A 或 B。");
        if(mode.equals("upstream")&&(!contains(groups,"A")||!contains(groups,"B")))throw ApiError.invalid("上游分组须同时提供 A 与 B 的映射。");
        ObjectNode e=base(a,a,"created","experimentId");
        e.put("baselineReleaseId",baseId).put("candidateId",candidate).put("candidateReleaseId",text(release,"id"))
                .put("gateId",gateId).put("routingMode",mode).put("salt",id()).put("activeBps",0).put("epoch",0)
                .put("name",body.path("name").asText("候选版本实验")).put("policyRevision",checked.path("policyRevision").asLong());
        e.set("groupMapping",groups);e.set("gateDigest",gate.get("reportDigest"));
        e.set("reportDigest",gate.get("reportDigest"));e.set("upstreamCapabilities",body.get("upstreamCapabilities"));
        e.put("upstreamSource",text(body,"upstreamSource"));
        addStages(c,e,checked,0);
        save(c,"experiments",e);
        return detail(c,e);
    }

    private static void addStages(Connection c,ObjectNode e,ObjectNode checked,int offset)throws SQLException{
        String a=text(e,"agentId"),expId=text(e,"id");
        for(var config:checked.path("effectiveStages")){
            var s=base(a,expId,"scheduled","stageId");
            s.setAll((ObjectNode)config);
            s.put("position",offset++).put("experimentId",expId);
            if(!e.hasNonNull("nextStageId"))e.set("nextStageId",s.get("id"));
            save(c,"stages",s);
            for(var metric:s.path("metrics")){
                var m=base(a,text(s,"id"),"frozen","metricRecordId");
                m.set("definition",metric);m.set("metricId",metric.get("metricId"));
                save(c,"metrics",m);
            }
        }
    }

    // 追加只登记计划。已冻结的审批和已生效的阶段均不能通过这里修改。
    private static ObjectNode append(Connection c,ObjectNode b)throws Exception{
        var e=experiment(c,b);
        check(e,b);live(e);
        String a=text(e,"agentId"),id=text(e,"id"),reason=required(b,"reason");
        if(pending(c,id)!=null)throw conflict("当前阶段已有申请，请先处理申请或撤销实验。");
        if(e.hasNonNull("nextStageId"))throw conflict("请先执行已排定的阶段。");
        if(!"active".equals(text(e,"status")))throw conflict("只有运行中的实验可以追加阶段。");
        QualityGates.require(c,a,text(e,"candidateId"),text(e,"baselineReleaseId"),text(e,"gateId"));
        var request=b.deepCopy();
        request.put("agentId",a).set("routingMode",e.get("routingMode"));
        request.set("upstreamCapabilities",e.get("upstreamCapabilities"));
        var checked=QualityStageRules.validate(c,request);
        if(!checked.path("errors").isEmpty())
            throw new ApiError(422,"METRIC_UNAVAILABLE","请修正阶段配置。").detail("errors",checked.get("errors"));
        var stages=checked.path("effectiveStages");
        if(stages.path(0).path("targetBps").asInt()<=e.path("activeBps").asInt())
            throw ApiError.invalid("追加阶段的流量必须大于当前生效比例。");
        var current=stage(c,e,text(e,"currentStageId"));
        addStages(c,e,checked,current.path("position").asInt()+1);
        e.withArray("planChanges").add(J.obj("actor",b.get("_actor"),"reason",reason,
                "at",Db.stamp(Db.now()),"fromBps",e.get("activeBps"),"stages",stages));
        save(c,"experiments",e);
        return detail(c,e);
    }

    // 只停用当前实验，绝不能把已经晋升的稳定版本切回更早的版本。
    private static ObjectNode stop(Connection c,ObjectNode b)throws Exception{
        var e=experiment(c,b);
        check(e,b);live(e);
        String a=text(e,"agentId"),id=text(e,"id"),reason=required(b,"reason");
        String now=Db.stamp(Db.now());
        boolean running="active".equals(text(e,"status"));
        var binding=require(c,"bindings",a);
        if(running){
            if(!id.equals(text(binding,"experimentId"))||!e.path("baselineReleaseId").equals(binding.get("stableReleaseId")))
                throw stale("生效实验或稳定版已经变化。");
            QualityPromotion.bind(binding,text(e,"baselineReleaseId"),QualityPromotion.baseline(c,e),null);
            save(c,"bindings",binding);
        }
        invalidateApproval(c,e,reason);
        for(var raw:list(c,"stages",a,id)){
            if(!Set.of("active","scheduled").contains(text(raw,"status")))continue;
            var stage=(ObjectNode)raw;
            stage.put("status",stage.hasNonNull("startedMs")?"stopped":"cancelled")
                 .put("endedAt",now).put("endedMs",Db.now());
            save(c,"stages",stage);
        }
        e.set("closure",J.obj("actor",b.get("_actor"),"reason",reason,"at",now,
              "previousBps",e.get("activeBps"),"stableReleaseId",binding.get("stableReleaseId")));
        e.put("epoch",e.path("epoch").asLong()+1).put("activeBps",0).put("stoppedAt",now)
                .put("status",running?"stopped":"cancelled");
        e.remove("nextStageId");
        save(c,"experiments",e);
        return detail(c,e);
    }

    // 最近通过与正在提审是两条独立事实。按准入报告生成时间找最新记录，不能按实验创建时间推测。
    public static ObjectNode overview(Connection c,String agent)throws SQLException{
        var binding=get(c,"bindings",agent);
        String stable=binding==null?"":text(binding,"stableReleaseId");
        var out=J.obj("agentId",agent,"stableReleaseId",stable);
        var latest=doc(Db.one(c,"""
                SELECT doc FROM quality_gates WHERE agent_id=? AND json_extract(doc,'$.decision')='pass'
                AND json_extract(doc,'$.impactId') IS NULL ORDER BY created_ms DESC,rowid DESC LIMIT 1
                """,agent));
        if(latest!=null)out.set("latestPassed",gateSummary(c,latest,stable));
        var active=doc(Db.one(c,"SELECT doc FROM quality_experiments WHERE agent_id=? AND state IN ('active','created')",agent));
        if(active!=null){
            String exp=text(active,"id");
            active.remove("salt");
            active.set("pendingApproval",pending(c,exp));
            active.set("gate",gateSummary(c,require(c,"gates",text(active,"gateId")),stable));
            var counts=Db.one(c,"SELECT count(*) AS n FROM quality_exposures x WHERE x.parent_id=? AND json_extract(x.doc,'$.arm')='B' AND "+QualityPopulation.exposures("x"),exp);
            active.set("exposureTotal",counts.get("n"));
            out.set("occupying",active);
        }
        return out;
    }
    private static ObjectNode gateSummary(Connection c,ObjectNode gate,String stable)throws SQLException{
        var batch=require(c,"batches",text(gate,"batchId"));
        var candidate=require(c,"changes",text(gate,"candidateId"));
        String reason=QualityGates.staleReason(c,gate);
        var out=J.obj("sampleCount",batch.get("acceptedCount"),"stale",!stable.equals(text(gate,"baselineReleaseId"))||!reason.isBlank());
        if(!gate.hasNonNull("decisionPurpose"))out.put("sourceNotice",reason.isBlank()?"旧报告未记录用途，已按两侧样本及原请求核对。":reason);
        for(String key:List.of("candidateId","releaseId","baselineReleaseId","gateId","batchId","reportDigest","targetStandardVersion","createdAt"))
            out.set(key,gate.get(key));
        var summaries=out.putArray("changes");
        for(var change:candidate.path("changes"))summaries.add(J.obj("objectKind",change.get("objectKind"),"fieldPath",change.get("fieldPath"),
                "nodeId",change.get("nodeId"),"resourceId",change.get("resourceId"),"edgeId",change.get("edgeId")));
        return out;
    }

    private static ObjectNode listRows(Connection c,int op,ObjectNode b)throws SQLException{
        String a=text(b,"agentId"),expId=text(b,"experimentId");
        if(a.isEmpty()&&!expId.isEmpty())a=text(experiment(c,b),"agentId");
        if(a.isBlank())throw ApiError.invalid("请选择 Agent。");
        var records=list(c,op==33?"experiments":"approvals",a,op==39&&!expId.isBlank()?expId:null);
        var result=J.arr();
        for(int i=records.size()-1;i>=0;i--){
            var row=(ObjectNode)records.get(i);
            if(!matches(row,b,"experimentId","approvalId"))continue;
            if(op==33&&!matches(row,b,"candidateId","candidateReleaseId"))continue;
            if(op==39){
                row.set("experimentRevision",require(c,"experiments",text(row,"parentId")).get("revision"));
                row.put("expectedRevision",row.path("revision").asInt());
            }else{
                row.remove("salt");
                var pending=pending(c,text(row,"id"));
                if(pending!=null){
                    row.set("pendingApproval",pending);
                    if("approved".equals(text(pending,"status")))row.put("status","pending_effect");
                }
            }
            if(text(b,"status").isBlank()||text(row,"status").equals(text(b,"status")))result.add(row);
        }
        return page(result,b);
    }
    private static ObjectNode pending(Connection c,String id)throws SQLException{
        return doc(Db.one(c,"SELECT doc FROM quality_approvals WHERE parent_id=? AND state IN ('pending','approved') LIMIT 1",id));
    }
    private static ObjectNode exposures(Connection c,ObjectNode e,String before)throws SQLException{
        String parent=text(e,"id");
        long time=Long.MAX_VALUE,pos=Long.MAX_VALUE;
        if(before!=null){
            var anchor=Db.one(c,"SELECT created_ms,rowid AS pos FROM quality_exposures x WHERE parent_id=? AND id=? AND "+QualityPopulation.exposures("x"),parent,before);
            if(anchor==null)throw ApiError.invalid("曝光分页已失效，请重新查看实验。");
            time=anchor.path("created_ms").asLong();pos=anchor.path("pos").asLong();
        }
        var page=J.arr();
        var result=J.obj("experimentId",parent,"agentId",e.get("agentId"),"exposures",page);
        var count=Db.one(c,"SELECT count(*) AS n FROM quality_exposures x WHERE parent_id=? AND "+QualityPopulation.exposures("x"),parent);
        result.set("exposureTotal",count.get("n"));
        for(var row:Db.all(c,"SELECT doc FROM quality_exposures x WHERE parent_id=? AND (created_ms,rowid)<(?,?) AND "+
                QualityPopulation.exposures("x")+" ORDER BY created_ms DESC,rowid DESC LIMIT 201",parent,time,pos)){
            if(page.size()==200){result.set("nextExposureId",page.path(199).get("id"));break;}
            var data=(ObjectNode)Checks.decoded(row,"doc");
            data.remove(List.of("subjectHash","stableSubjectHash"));
            page.add(data);
        }
        return result;
    }
    private static ObjectNode detail(Connection c,ObjectNode e)throws SQLException{
        String a=text(e,"agentId"),id=text(e,"id");var view=e.deepCopy();
        view.remove("salt");
        var binding=get(c,"bindings",a);
        view.set("gate",gateSummary(c,require(c,"gates",text(e,"gateId")),binding==null?"":text(binding,"stableReleaseId")));
        view.put("canStop",Set.of("active","created").contains(text(e,"status")));
        view.put("canAppendStages","active".equals(text(e,"status"))&&!e.hasNonNull("nextStageId")&&!e.hasNonNull("pendingApprovalId"));
        view.set("stages",list(c,"stages",a,id));
        for(var stage:view.path("stages")){
            String issue=QualityMetrics.frozenIssue(stage);
            if(!issue.isEmpty()){
                ((ObjectNode)stage).put("metricError",issue);
                if(stage.path("stageId").equals(e.path("nextStageId"))||stage.path("stageId").equals(e.path("currentStageId")))
                    view.put("metricError",issue).put("canAppendStages",false);
            }
        }
        view.set("approvals",list(c,"approvals",a,id));view.set("pendingApproval",pending(c,id));
        if("approved".equals(text(view.path("pendingApproval"),"status")))view.put("status","pending_effect");
        view.set("effects",list(c,"effects",a,id));view.set("reports",list(c,"reports",a,id));
        var rollbacks=list(c,"rollbacks",a,id);
        if(!rollbacks.isEmpty())view.set("rollback",rollbacks.get(rollbacks.size()-1));
        var stats=J.obj("A",0,"B",0,"excluded",0);
        view.put("trafficPurpose",QualityPopulation.PURPOSE);
        for(var stat:Db.all(c,"SELECT json_extract(doc,'$.arm') AS arm,count(*) AS n FROM quality_assignments a WHERE parent_id=? AND "+
                "EXISTS(SELECT 1 FROM quality_requests qr WHERE qr.agent_id=a.agent_id AND qr.parent_id=json_extract(a.doc,'$.sessionKey') AND "+
                QualityPopulation.requests("qr")+") GROUP BY json_extract(doc,'$.arm')",id))
            stats.set(text(stat,"arm"),stat.get("n"));
        view.set("assignmentStats",stats);
        view.setAll(exposures(c,e,null));
        var writes=J.arr();
        for(var row:Db.all(c,"""
            SELECT t.doc FROM quality_calls t JOIN quality_exposures x ON t.parent_id=x.id
            WHERE x.parent_id=? AND (json_extract(x.doc,'$.arm')='B' OR json_extract(x.doc,'$.monitoringOnly')=1)
              AND (t.state IN ('unknown','dispatching','started','running') OR json_extract(t.doc,'$.delivery')='unknown'
                OR json_extract(t.doc,'$.result.delivery')='unknown') AND json_extract(t.doc,'$.type') IN ('api','mcp')
            """,id)){
            var call=Checks.decoded(row,"doc");
            writes.add(J.obj("callId",call.get("callId"),"runId",call.get("parentId"),"operationId",call.get("operationId"),"status",call.get("status")));
        }
        view.set("pendingWrites",writes);
        if("active".equals(text(e,"status"))&&e.hasNonNull("currentStageId")){
            var report=stageReport(c,e,stage(c,e,text(e,"currentStageId")),J.obj(),view.path("gate").path("stale").asBoolean());
            if(report.path("gateStale").asBoolean())view.put("canAppendStages",false);
            view.set("recommendation",report);view.set("reportDigest",report.get("reportDigest"));
        }
        if(e.hasNonNull("nextStageId"))view.set("targetBps",stage(c,e,text(e,"nextStageId")).get("targetBps"));
        if(view.has("rollback")){
            long stop=view.path("rollback").path("effectiveMs").asLong();
            var count=Db.one(c,"SELECT count(*) AS n FROM quality_exposures WHERE parent_id=? AND created_ms>=? AND json_extract(doc,'$.releaseId')=? AND json_extract(doc,'$.acceptedMs')>=?",id,stop,text(e,"candidateReleaseId"),stop);
            view.put("postRollbackExposures",count.path("n").asLong());
            ((ObjectNode)view.path("rollback")).put("newCandidateExposures",count.path("n").asLong());
        }
        return view;
    }
    private static ObjectNode metrics(Connection c,ObjectNode b,int op)throws SQLException{
        var exp=experiment(c,b);var s=stage(c,exp,required(b,"stageId"));
        if(!s.hasNonNull("startedMs"))throw conflict("本阶段尚未生效。");
        boolean stale="active".equals(text(exp,"status"))&&text(s,"id").equals(text(exp,"currentStageId"))
                &&QualityGates.staleReport(c,require(c,"gates",text(exp,"gateId")));
        return stageReport(c,exp,s,op==40?b:J.obj(),stale);
    }
    private static ObjectNode stageReport(Connection c,ObjectNode exp,ObjectNode stage,JsonNode filter,boolean stale)throws SQLException{
        var changes=KnowledgeReferences.switches(c,text(exp,"id"));
        if(!changes.isEmpty()){
            // 时间与版本用于解释分段。用户可能只有 Agent 查看权限，不应带出知识库与变更编号。
            for(var change:changes)((ObjectNode)change).remove(List.of("libraryId","knowledgeChangeId"));
            stage.set("knowledgeSwitches",changes);
        }
        if(stale)stage.put("gateStale",true);
        return QualityStageRules.report(c,exp,stage,filter);
    }
    private static ObjectNode eligible(Connection c,ObjectNode e)throws Exception{
        String a=text(e,"agentId");
        if(!text(require(c,"bindings",a),"stableReleaseId").equals(text(e,"baselineReleaseId")))throw stale("当前稳定版已变化。");
        var gate=QualityGates.require(c,a,text(e,"candidateId"),text(e,"baselineReleaseId"),text(e,"gateId"));
        if(!text(gate,"reportDigest").equals(text(e,"gateDigest")))throw stale("准入报告已变化。");
        var next=stage(c,e,text(e,"nextStageId"));
        String issue=QualityMetrics.frozenIssue(next);
        if(!issue.isBlank())throw new ApiError(409,"GATE_BLOCKED",issue);
        if(e.path("activeBps").asInt()==0)return gate;
        var active=stage(c,e,text(e,"currentStageId"));
        var report=QualityStageRules.report(c,e,active,J.obj());
        if(!text(report,"decision").equals("recommend"))throw new ApiError(409,"GATE_BLOCKED",
                report.path("reason").asText("当前阶段尚未达到放量条件。")).detail("checks",report.get("checks"));
        return report;
    }
    private static ObjectNode submit(Connection c,ObjectNode b)throws Exception{
        var e=experiment(c,b);live(e);check(e,b);
        String a=text(e,"agentId"),id=text(e,"id"),target=required(b,"stageId");
        if(pending(c,id)!=null)throw conflict("已有一份审批待处理。");
        if(!target.equals(text(e,"nextStageId")))throw stale("只允许申请相邻的下一阶段。");
        var s=stage(c,e,target);
        if(!b.path("targetBps").isIntegralNumber()||!b.path("fromBps").isIntegralNumber()||!b.path("fromBps").canConvertToInt()||
                !s.get("targetBps").equals(b.get("targetBps"))||e.path("activeBps").asInt()!=b.path("fromBps").asInt(-1)||
                b.path("targetBps").asInt()<=e.path("activeBps").asInt())throw stale("当前比例或目标比例已变化。");
        var report=eligible(c,e);
        if(!text(report,"reportDigest").equals(required(b,"reportDigest")))throw stale("报告已更新，请查看最新指标。");
        var snapshot=base(a,id,"frozen","reportId");snapshot.set("report",report);
        snapshot.set("stageId",e.get("currentStageId"));snapshot.set("targetStageId",s.get("id"));snapshot.set("reportDigest",report.get("reportDigest"));
        save(c,"reports",snapshot);
        var approval=base(a,id,"pending","approvalId");
        approval.put("stageId",target).put("experimentId",id).put("fromBps",e.path("activeBps").asInt())
                .put("targetBps",s.path("targetBps").asInt()).put("requestedBy",text(b,"_actor"))
                .put("epoch",e.path("epoch").asLong()).put("reportId",text(snapshot,"id")).put("reportDigest",text(report,"reportDigest"));
        if(TeamAccess.current()!=null)approval.put("separateApproval",TeamService.separate(c));
        approval.set("candidateId",e.get("candidateId"));approval.set("baselineReleaseId",e.get("baselineReleaseId"));
        e.set("pendingApprovalId",approval.get("id"));
        save(c,"experiments",e);
        approval.set("experimentRevision",e.get("revision"));
        return save(c,"approvals",approval);
    }
    private static ObjectNode decide(Connection c,ObjectNode b)throws Exception{
        var approval=owned(c,"approvals",required(b,"approvalId"),text(b,"agentId"));
        var e=require(c,"experiments",text(approval,"experimentId"));
        String decision=required(b,"decision");
        if(!Set.of("approve","reject").contains(decision))throw ApiError.invalid("请选择批准或驳回。");
        if(text(e,"status").equals("rolled_back")||text(approval,"status").equals("invalidated"))throw stale("实验已停止或原申请已失效。");
        // 老客户端只传申请编号和修订号。若同时回传核对范围，必须和原申请完全一致。
        for(String field:List.of("experimentId","candidateId","baselineReleaseId","stageId","reportDigest","fromBps","targetBps")){
            if(b.has(field)&&!b.get(field).equals(approval.path(field)))throw stale("审批范围已变化，请重新核对原申请。");
        }
        if(!text(approval,"status").equals("pending")){
            if(decision.equals(text(approval,"decision")))return approval;
            throw stale("此申请已有决定。");
        }
        check(approval,b);live(e);
        var revision=b.path("experimentRevision");
        if(!revision.isIntegralNumber()||!revision.canConvertToLong()||e.path("revision").asLong()!=revision.longValue()||
                !text(e,"pendingApprovalId").equals(text(approval,"id"))||
                !text(e,"nextStageId").equals(text(approval,"stageId"))||
                e.path("epoch").asLong()!=approval.path("epoch").asLong())throw stale("审批范围已失效。");
        if(decision.equals("approve")){
            var report=eligible(c,e);
            if(!text(report,"reportDigest").equals(text(approval,"reportDigest")))throw stale("报告有变化，请驳回旧申请后重新提审。");
        }
        String reason=decisionReason(b);
        approval.put("decision",decision).put("decidedBy",text(b,"_actor")).put("decidedAt",Db.stamp(Db.now())).put("reason",reason);
        if(decision.equals("reject")){
            approval.put("status","rejected");e.remove("pendingApprovalId");
        }else{
            approval.put("status","approved").put("effectId",id());
            if(text(e,"routingMode").equals("user_hash")){
                activate(c,e,approval,"local",J.tree(e.path("revision").asLong()+1));
                var effect=base(text(e,"agentId"),text(e,"id"),"applied","receiptId");
                effect.put("eventId",text(approval,"effectId")).put("source","local").put("applied",true);
                for(String k:List.of("stageId","effectId","targetBps","effectiveAt","approvalId"))effect.set(k,approval.get(k));
                save(c,"effects",effect);
            }
        }
        save(c,"experiments",e);approval.set("experimentRevision",e.get("revision"));
        return save(c,"approvals",approval);
    }

    private static void activate(Connection c,ObjectNode e,ObjectNode approval,String source,JsonNode sourceRevision)throws SQLException{
        live(e);
        String a=text(e,"agentId"),ex=text(e,"id");
        var s=stage(c,e,text(approval,"stageId"));
        if(!"approved".equals(text(approval,"status"))||!text(e,"pendingApprovalId").equals(text(approval,"id"))||
                !text(e,"nextStageId").equals(text(s,"id"))||e.path("epoch").asLong()!=approval.path("epoch").asLong()||
                e.path("activeBps").asInt()!=approval.path("fromBps").asInt())throw stale("该切流指令已失效。");
        var binding=require(c,"bindings",a);
        if(!text(binding,"stableReleaseId").equals(text(e,"baselineReleaseId")))throw stale("稳定版本已变化。");
        long now=Db.now();
        if(e.hasNonNull("currentStageId")){
            var prev=stage(c,e,text(e,"currentStageId"));
            prev.put("status","closed").put("endedMs",now).put("endedAt",Db.stamp(now));
            save(c,"stages",prev);
        }
        s.put("startedMs",now).put("startedAt",Db.stamp(now)).put("effectiveAt",Db.stamp(now)).put("status","active");
        s.set("approvalId",approval.get("id"));save(c,"stages",s);
        int target=s.path("targetBps").asInt();
        e.put("activeBps",target).put("status",target==10000?"completed":"active").put("effectSource",source);
        e.set("sourceRevision",sourceRevision);e.set("currentStageId",s.get("id"));e.remove("pendingApprovalId");
        var next=Db.one(c,"SELECT id FROM quality_stages WHERE parent_id=? AND json_extract(doc,'$.position')=?",ex,s.path("position").asInt()+1);
        if(next==null)e.putNull("nextStageId");else e.set("nextStageId",next.get("id"));
        approval.put("status","applied").put("effectiveAt",Db.stamp(now));
        // 首档只登记新实验，不能覆盖稳定版的升稳凭据。全量批准后才切换稳定指针。
        var prior=QualityPromotion.stable(c,binding);
        if(prior==null)e.putNull(QualityPromotion.BASE);else e.set(QualityPromotion.BASE,prior.get("id"));
        if(target==10000)QualityPromotion.bind(binding,text(e,"candidateReleaseId"),e,null);
        else QualityPromotion.bind(binding,text(e,"baselineReleaseId"),prior,e);
        save(c,"bindings",binding);
    }

    private static ObjectNode receipt(Connection c,ObjectNode b)throws Exception{
        var e=experiment(c,b);String source=required(b,"_source"),eventId=required(b,"eventId"),effectId=required(b,"effectId");
        if(!"upstream".equals(text(e,"routingMode")))throw stale("本地哈希实验没有上游切流回执。");
        if(!text(e,"upstreamSource").isBlank()&&!source.equals(text(e,"upstreamSource"))||
           !text(e,"effectSource").isBlank()&&!source.equals(text(e,"effectSource")))throw new ApiError(403,"SOURCE_DENIED","回执来源与实验不匹配。");
        var prior=doc(Db.one(c,"SELECT doc FROM quality_effects WHERE json_extract(doc,'$.source')=? AND json_extract(doc,'$.eventId')=?",source,eventId));
        String digest=J.hash(J.arr(e.get("id"),effectId,b.get("targetBps"),b.get("stageId"),b.get("sourceRevision"),b.get("occurredAt")));
        if(prior!=null){
            if(!text(prior,"digest").equals(digest))throw new ApiError(409,"IDEMPOTENCY_CONFLICT","回执编号已对应其他指令。");
            prior.put("duplicate",true).put("activeBps",e.path("activeBps").asInt());return prior;
        }
        if(!b.hasNonNull("sourceRevision")||!b.hasNonNull("targetBps"))throw ApiError.invalid("请提供生效策略修订与目标比例。");
        range(b,"sourceRevision",1,Long.MAX_VALUE);range(b,"targetBps",1,10000);
        ObjectNode approval=doc(Db.one(c,"SELECT doc FROM quality_approvals WHERE parent_id=? AND json_extract(doc,'$.effectId')=?",text(e,"id"),effectId));
        if(approval==null||!text(approval,"stageId").equals(required(b,"stageId"))||approval.path("targetBps").asInt()!=b.path("targetBps").asInt())
            throw stale("回执未匹配正确的实验阶段和批准范围。");
        var effect=base(text(e,"agentId"),text(e,"id"),"ignored","receiptId");
        effect.put("eventId",eventId).put("source",source).put("effectId",effectId).put("digest",digest).put("applied",false)
                .put("occurredAt",Db.stamp(millis(b.get("occurredAt"),Db.now()))).put("receivedAt",Db.stamp(Db.now()));
        for(String k:List.of("targetBps","stageId","sourceRevision"))effect.set(k,b.get(k));
        effect.set("approvalId",approval.get("id"));effect.set("experimentId",e.get("id"));
        if(text(approval,"status").equals("approved")&&e.path("revision").asLong()==approval.path("experimentRevision").asLong()
                &&Set.of("active","created").contains(text(e,"status"))){
            if(b.path("sourceRevision").isNumber()&&e.path("sourceRevision").isNumber()&&b.path("sourceRevision").asLong()<=e.path("sourceRevision").asLong())
                throw stale("上游分流修订已过期。");
            try{
                var report=eligible(c,e);
                if(!text(report,"reportDigest").equals(text(approval,"reportDigest")))throw stale("批准后报告证据发生变化，须重新提审。");
            }catch(ApiError unavailable){
                invalidate(c,e,"准入或阶段依据已失效");
                effect.put("activeBps",e.path("activeBps").asInt()).put("reason","stale_report");
                return save(c,"effects",effect);
            }
            activate(c,e,approval,source,b.get("sourceRevision"));
            save(c,"experiments",e);approval.set("experimentRevision",e.get("revision"));
            save(c,"approvals",approval);
            effect.put("applied",true).put("status","applied").set("effectiveAt",approval.get("effectiveAt"));
        }else effect.put("reason","stale_effect");
        effect.set("activeBps",e.get("activeBps"));
        return save(c,"effects",effect);
    }
    private static void invalidateApproval(Connection c,ObjectNode e,String reason)throws SQLException{
        var approval=pending(c,text(e,"id"));
        if(approval!=null){
            approval.put("status","invalidated").put("invalidatedAt",Db.stamp(Db.now())).put("invalidationReason",reason);
            save(c,"approvals",approval);
        }
        e.remove("pendingApprovalId");
    }
    private static void invalidate(Connection c,ObjectNode e,String reason)throws SQLException{
        invalidateApproval(c,e,reason);
        if(e.path("activeBps").asInt()==0)e.put("status","invalidated");
        save(c,"experiments",e);
    }
    static ObjectNode rollback(Connection c,ObjectNode request,ObjectNode finding,ObjectNode policy)throws Exception{
        if(!QualityPopulation.eligible(request))return null;
        if(!text(request,"trafficSource").equals("online"))return null;
        var exposure=get(c,"exposures",text(request,"runId"));
        if(exposure==null||!request.path("releaseId").equals(exposure.path("releaseId")))return null;
        String a=text(request,"agentId"),assigned=text(exposure,"experimentId");
        if(assigned.isBlank()||!a.equals(text(exposure,"agentId")))return null;
        var owner=owned(c,"experiments",assigned,a);
        var binding=require(c,"bindings",a);
        String exposed=text(exposure,"releaseId");
        boolean candidate="B".equals(text(exposure,"arm"))||QualityRouting.monitor(exposure);
        ObjectNode e=owner;
        if(!candidate){
            if(!exposed.equals(text(owner,"baselineReleaseId")))return null;
            e=QualityPromotion.baseline(c,owner);
            if(e==null||exposure.hasNonNull(QualityPromotion.STABLE)&&!e.get("id").equals(exposure.get(QualityPromotion.STABLE)))return null;
        }
        if(!exposed.equals(text(e,"candidateReleaseId")))return null;
        if("rolled_back".equals(text(e,"status")))return get(c,"rollbacks",text(e,"rollbackId"));
        String exp=text(e,"id"),live=text(binding,"experimentId");
        ObjectNode dependent=null;
        if("completed".equals(text(e,"status"))){
            var promoted=QualityPromotion.stable(c,binding);
            if(promoted==null||!exp.equals(text(promoted,"id")))return null;
            // 只有问题发布物仍在服务时，才可连同以它为基线的新一代一起停流。
            dependent=doc(Db.one(c,"SELECT doc FROM quality_experiments WHERE agent_id=? AND state IN ('created','active')",a));
            if(dependent!=null&&(!exposed.equals(text(dependent,"baselineReleaseId"))
                    ||"active".equals(text(dependent,"status"))&&!live.equals(text(dependent,"id"))))return null;
        }else if(!"active".equals(text(e,"status"))||!exp.equals(live)
                ||!e.path("baselineReleaseId").equals(binding.path("stableReleaseId")))return null;
        String fallback=text(owned(c,"releases",text(e,"baselineReleaseId"),a),"id");
        var prior=QualityPromotion.baseline(c,e);
        long now=Db.now();
        if(dependent!=null){
            if("active".equals(text(dependent,"status")))retire(c,dependent,request,finding,policy,fallback,now,exp);
            else invalidate(c,dependent,"基线版本触发严重风险，原审批已失效。");
        }
        var stop=retire(c,e,request,finding,policy,fallback,now,exp);
        QualityPromotion.bind(binding,fallback,prior,null);
        save(c,"bindings",binding);
        return stop;
    }

    private static ObjectNode retire(Connection c,ObjectNode e,ObjectNode request,ObjectNode finding,ObjectNode policy,
                                     String fallback,long now,String sourceExperiment)throws SQLException{
        String a=text(e,"agentId"),exp=text(e,"id");
        long epoch=e.path("epoch").asLong()+1;
        var stop=base(a,exp,"applied","rollbackId");
        stop.put("epoch",epoch).put("effectiveMs",now).put("effectiveAt",Db.stamp(now)).put("experimentId",exp);
        stop.put("stableReleaseId",fallback).put("riskExperimentId",sourceExperiment);
        stop.set("previousBps",e.get("activeBps"));
        stop.set("candidateId",e.get("candidateId"));stop.set("riskEventId",finding.get("id"));
        stop.set("runId",request.get("runId"));stop.set("evidenceRefs",finding.get("evidenceRefs"));
        stop.set("ruleRevision",policy.get("revision"));stop.set("reason",finding.get("reason"));
        save(c,"rollbacks",stop);
        TeamService.logRollback(c,exp,policy.path("revision").asLong());
        invalidateApproval(c,e,"风险停流，原申请及切流指令已失效。");
        var stage=stage(c,e,text(e,"currentStageId"));
        stage.put("status","stopped").put("endedMs",now).put("endedAt",Db.stamp(now));
        save(c,"stages",stage);
        e.put("status","rolled_back").put("epoch",epoch).put("activeBps",0).put("stoppedAt",Db.stamp(now));
        e.remove("nextStageId");e.set("rollbackId",stop.get("id"));
        if(!sourceExperiment.equals(exp))e.put("baselineStopped",true);
        save(c,"experiments",e);
        return stop;
    }
}

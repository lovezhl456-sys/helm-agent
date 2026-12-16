package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.*;
import java.sql.*;
import java.util.*;
import static local.modelui.QualityOperations.*;
import static local.modelui.QualityStore.*;

/** 逐轮规则和会话深检分开排队。只有请求已完成、会话已关闭时才读取整场上下文。 */
final class QualityInspection {
    private final Quality q;
    private final QualityOutcomes outcomes;
    private final String owner=id();
    private static final String NEW_TURNS="""
        SELECT r.doc FROM quality_requests r
        WHERE r.state IN ('succeeded','failed','cancelled') AND json_extract(r.doc,'$.trafficSource')='online'
          AND NOT EXISTS (SELECT 1 FROM quality_inspection_turns t WHERE t.id=r.id)
        ORDER BY r.created_ms,r.rowid LIMIT 64
        """;
    private static final String DUE="""
        SELECT s.id FROM quality_sessions s LEFT JOIN quality_policies p ON p.id=s.agent_id
        WHERE s.state='open' AND json_extract(s.doc,'$.trafficSource')='online'
          AND (json_extract(s.doc,'$.endSignal') IS NOT NULL
               OR json_extract(s.doc,'$.lastActivityMs') + 1000 * coalesce(json_extract(p.doc,'$.inspection.idleSec'),900)<=?)
          AND NOT EXISTS (SELECT 1 FROM quality_requests r WHERE r.parent_id=s.id AND r.state NOT IN ('succeeded','failed','cancelled'))
        LIMIT 64
        """;
    QualityInspection(Quality q,QualityOutcomes outcomes){this.q=q;this.outcomes=outcomes;}

    ObjectNode handle(int op,ObjectNode b){
        return switch(op){
            case 6 -> q.db.tx(c->end(c,b));
            case 12 -> q.db.read(c->listInspections(c,b));
            case 13 -> q.db.read(c->detail(c,b));
            case 14 -> q.db.tx(c->review(c,b));
            default -> throw ApiError.invalid("无效的巡检操作。");
        };
    }
    static ObjectNode finding(Connection c,String findingId)throws SQLException{return require(c,"findings",findingId);}
    private static final int RETIRE_PAGE=100;

    private static ObjectNode fields(JsonNode row,String... names){
        var out=J.obj();
        for(String key:names)if(row.path(key).isValueNode())out.set(key,row.get(key));
        return out;
    }

    // 幂等命令只需要证明哪次复核生效。说明、模型判定原文与证据只在巡检详情中保留一份。
    static ObjectNode reviewReceipt(JsonNode response){
        var receipt=fields(response,"reviewId","revision");
        receipt.set("effectiveFinding",fields(response.path("effectiveFinding"),"id","findingId","inspectionId",
                "agentId","runId","itemId","reviewId","reviewStatus","status","revision","action"));
        return receipt;
    }

    // 保留业务时点和排序。更新文档修订，已有指标窗口按原请求编号重新核对。
    private static void replaceEvidence(Connection c,String table,ObjectNode row)throws SQLException{
        row.put("revision",row.path("revision").asLong()+1);
        Db.exec(c,"UPDATE "+QualityStore.table(table)+" SET doc=?,revision=revision+1 WHERE id=?",J.json(row),text(row,"id"));
        QualityRiskWindow.changed(table,row);
    }

    static void expireEvidence(Connection c,List<String> ids,long now)throws SQLException{
        if(ids.isEmpty())return;
        String filter=" IN ("+String.join(",",Collections.nCopies(ids.size(),"?"))+")";
        String run=Db.mysql(c)?"run_id":"json_extract(doc,'$.runId')";
        for(var row:Db.all(c,"SELECT doc FROM quality_findings WHERE "+run+filter,ids.toArray())){
            var f=doc((ObjectNode)row);
            f.remove(List.of("evidence","evidenceRefs","observations","reason","description"));
            if(f.has("reviews")){
                var history=J.arr();
                for(var review:f.path("reviews"))
                    history.add(fields(review,"reviewId","decision","reviewer","at","previousStatus"));
                f.set("reviews",history);
            }
            f.put("contentExpired",true).put("expiredAtMs",now);
            replaceEvidence(c,"findings",f);
        }
        for(var row:Db.all(c,"SELECT doc FROM quality_inspection_turns WHERE id"+filter,ids.toArray())){
            var turn=doc((ObjectNode)row);
            String id=text(turn,"id");
            // 早期版本可能在 passedItems 中直接保留模型原文；只有核实过的位置可参与历史统计。
            if(turn.has("passedItems")){
                var passed=J.obj();
                turn.path("passedItems").properties().forEach(entry->{
                    if(!QualityInspectionEvidence.verifiedPass(id,entry.getValue()))return;
                    var refs=passed.putArray(entry.getKey());
                    for(var item:entry.getValue())refs.add(fields(item,"runId","turnId","message","index",
                            "nodeId","edgeId","callId","operationId","outcomeId","evidenceId"));
                });
                turn.set("passedItems",passed);
            }
            turn.put("contentExpired",true).put("expiredAtMs",now);
            replaceEvidence(c,"inspection_turns",turn);
            var inspection=get(c,"inspections",text(turn,"parentId"));
            if(inspection!=null&&inspection.has("lastQuestion")&&turn.path("turnId").equals(inspection.path("lastTurnId"))){
                inspection.remove("lastQuestion");
                replaceEvidence(c,"inspections",inspection);
            }
        }
    }

    // 兼容已清理运行、但仍保留复核原文的旧库。旧命令可能早于本次七天窗口，统一缩为同构回执。
    static boolean expireLegacy(Connection c,long now)throws SQLException{
        var ids=new ArrayList<String>();
        for(var row:Db.all(c,"""
                SELECT t.id FROM quality_inspection_turns t JOIN quality_requests r ON r.id=t.id
                 WHERE json_extract(r.doc,'$.contentExpired') IS NOT NULL
                   AND json_extract(t.doc,'$.contentExpired') IS NULL LIMIT %d
                """.formatted(RETIRE_PAGE)))ids.add(text(row,"id"));
        expireEvidence(c,ids,now);
        String op=Db.mysql(c)?"operation_no":"json_extract(doc,'$.op')";
        var old=Db.all(c,"SELECT doc FROM quality_commands WHERE "+op+"=14 AND ("+
                "json_extract(doc,'$.response.effectiveFinding.reviews') IS NOT NULL OR "+
                "json_extract(doc,'$.response.effectiveFinding.observations') IS NOT NULL OR "+
                "json_extract(doc,'$.response.effectiveFinding.evidence') IS NOT NULL OR "+
                "json_extract(doc,'$.response.effectiveFinding.evidenceRefs') IS NOT NULL OR "+
                "json_extract(doc,'$.response.effectiveFinding.reason') IS NOT NULL) LIMIT "+RETIRE_PAGE);
        for(var row:old){
            var command=doc((ObjectNode)row);
            command.set("response",reviewReceipt(command.path("response")));
            replaceEvidence(c,"commands",command);
        }
        if(Db.mysql(c)||Db.one(c,"SELECT 1 FROM sqlite_schema WHERE type='table' AND name='team_audit'")!=null)
            Db.exec(c,"UPDATE team_audit SET reason='巡检复核' WHERE reason<>'巡检复核' "+
                    "AND object_id LIKE '/api/model-ui/v1/quality/inspections/%/reviews'");
        return old.size()==RETIRE_PAGE||ids.size()==RETIRE_PAGE;
    }

    private static ApiError expired(){
        return new ApiError(409,"EVIDENCE_EXPIRED","此轮巡检证据已到期，仅可核对已有复核结论。请使用仍有完整证据的请求。");
    }
    private static ObjectNode inspection(Connection c,JsonNode session)throws SQLException{
        String key=text(session,"id"),a=text(session,"agentId");
        ObjectNode current=doc(Db.one(c,"SELECT doc FROM quality_inspections WHERE parent_id=?",key));
        if(current!=null)return current;
        var v=base(a,key,"collecting","inspectionId");
        v.put("sessionKey",key).set("sessionId",session.get("sessionId"));
        v.putArray("runIds");v.putArray("reasons");v.putArray("riskSignals");v.putArray("standardVersions");
        v.put("deepCount",0).put("turnCount",0);
        return save(c,"inspections",v);
    }
    private ObjectNode end(Connection c,ObjectNode b)throws Exception{
        String a=agent(c,b),key=required(b,"sessionKey");
        var session=owned(c,"sessions",key,a);
        if(!text(session,"trafficSource").equals("online")||!text(session,"sourceSystem").equals(text(b,"_source")))
            throw new ApiError(403,"SOURCE_DENIED","结束信号与会话来源不匹配。");
        for(String k:List.of("channel","environment"))if(b.has(k)&&!text(b,k).equals(text(session,k)))throw new ApiError(403,"SOURCE_DENIED","结束信号与会话信息不匹配。");
        String event=required(b,"eventId"),turn=required(b,"lastTurnId");
        if(!turn.equals(text(session,"lastTurnId")))throw conflict("结束信号未指向最新轮次。");
        if(!session.has("endSignal")){
            session.put("endEventId",event);
            session.set("endSignal",J.obj("eventId",event,"lastTurnId",turn,"receivedAt",Db.stamp(Db.now()),
                    "occurredAt",Db.stamp(millis(b.get("occurredAt"),Db.now()))));
            save(c,"sessions",session);
        }
        var row=close(c,session);
        return J.obj("sessionKey",key,"inspectionId",row.get("inspectionId"),"status",row.get("status"),
                "endReason",row.path("endReason").asText("signal"));
    }
    private ObjectNode close(Connection c,ObjectNode session)throws Exception{
        var row=inspection(c,session);
        if(!text(session,"status").equals("open"))return row;
        String key=text(session,"id"),a=text(session,"agentId");
        JsonNode settings=QualityPolicy.get(c,a).path("inspection");
        boolean explicit=session.has("endSignal")&&text(session.path("endSignal"),"lastTurnId").equals(text(session,"lastTurnId"));
        if(!explicit&&session.path("lastActivityMs").asLong()+1000L*settings.path("idleSec").asLong(900)>Db.now())return row;
        boolean eligible=true;
        for(var r:list(c,"requests",a,key)){
            if(!Set.of("succeeded","failed","cancelled").contains(text(r,"status")))return row;
            if(!QualityPopulation.eligible(r))eligible=false;
            process(c,(ObjectNode)r);
        }
        row=inspection(c,session);
        if(row.path("turnCount").asInt()==0)return row;
        String reason=explicit?"signal":"timeout",ended=Db.stamp(Db.now());
        session.put("endReason",reason).put("endedAt",ended).put("status","closed");
        save(c,"sessions",session);
        if(!eligible){
            row.put("status","skipped").put("endReason",reason).put("endedAt",ended).put("excluded",true);
            return save(c,"inspections",row);
        }
        row.put("trafficPurpose",QualityPopulation.PURPOSE);
        int sample=settings.path("sampleBps").asInt(0);
        boolean risk=!row.path("riskSignals").isEmpty();
        int bucket=(int)(Long.parseLong(J.hash(J.arr(a,key,settings.path("sampleSeed").asText())).substring(0,8),16)%10000);
        if(risk)addUnique((ArrayNode)row.get("reasons"),"risk");
        else if(bucket<sample)addUnique((ArrayNode)row.get("reasons"),"random");
        row.put("sampleBps",risk?10000:sample).put("sampleBucket",bucket).put("endReason",reason).put("endedAt",ended);
        row.put("status",risk||bucket<sample?"queued":"skipped");
        return save(c,"inspections",row);
    }
    void collect(){
        var turns=q.db.read(c->Db.all(c,NEW_TURNS));
        QualityRiskWindow.prepare(q.db,turns);
        for(JsonNode row:turns)q.db.tx(c->{process(c,(ObjectNode)Checks.decoded(row,"doc"));return null;});
        var sessions=q.db.read(c->Db.all(c,DUE,Db.now()));
        for(JsonNode row:sessions)q.db.tx(c->close(c,require(c,"sessions",text(row,"id"))));
    }

    private void process(Connection c,ObjectNode r)throws Exception{
        String runId=text(r,"runId"),a=text(r,"agentId");
        if(!text(r,"trafficSource").equals("online")||get(c,"inspection_turns",runId)!=null)return;
        var session=require(c,"sessions",text(r,"sessionKey"));
        var row=inspection(c,session);
        row.set("trafficPurpose",r.get("trafficPurpose"));
        if(!QualityPopulation.eligible(r)||r.path("contentExpired").asBoolean()){
            addUnique((ArrayNode)row.get("runIds"),runId);
            row.put("turnCount",row.path("runIds").size()).put("lastTurnId",text(r,"turnId"));
            save(c,"inspections",row);
            save(c,"inspection_turns",J.obj("id",runId,"agentId",a,"parentId",row.get("id"),"runId",runId,
                    "status","excluded","turnId",r.get("turnId"),"trafficPurpose",r.get("trafficPurpose")));
            return;
        }
        long when=millis(r.path("occurredAt"),millis(r.path("createdAt"),Db.now()));
        var policy=QualityPolicy.atTime(c,a,when);
        var standard=QualityPolicy.active(c,a,when);
        String version=standard==null?"":text(standard,"standardVersion");
        var ctx=q.traffic.detail(c,runId);
        // 领取和写入分处两个事务。若刚好清理了这一轮，下次按过期记录处理，不能写回旧问题。
        if(ctx.path("request").path("contentExpired").asBoolean())return;
        var risk=J.arr();
        String question=text(r,"input");
        if(!text(r,"status").equals("succeeded"))risk.add("execution_"+text(r,"status"));
        for(JsonNode key:policy.path("inspection").path("riskKeywords"))
            if(!key.asText().isBlank()&&question.contains(key.asText()))addUnique(risk,key.asText());
        for(JsonNode call:ctx.path("calls")){
            if("failed".equals(text(call,"status")))addUnique(risk,"tool_error");
            if("knowledge".equals(text(call,"type"))&&call.path("result").path("hits").isArray()&&call.path("result").path("hits").isEmpty())addUnique(risk,"zero_hit");
        }
        for(var rule:policy.path("riskRules")){
            if(!"rule".equals(rule.path("evidenceType").asText("rule"))||standard==null||!hasItem(standard,text(rule,"itemId")))continue;
            var hit=QualityRisk.matchesRule(rule,r,ctx);
            if(hit!=null){
                addUnique(risk,text(rule,"itemId"));
                QualityRisk.record(c,row,r,standard,policy,hit,"rule");
            }
        }
        if(standard!=null)QualityRisk.metrics(c,row,r,standard,policy);
        for(JsonNode signal:risk)addUnique((ArrayNode)row.get("riskSignals"),signal.asText());
        if(!risk.isEmpty())addUnique((ArrayNode)row.get("reasons"),"risk");
        addUnique((ArrayNode)row.get("runIds"),runId);
        addUnique((ArrayNode)row.get("standardVersions"),version);
        row.put("turnCount",row.path("runIds").size()).put("lastTurnId",text(r,"turnId"));
        row.put("lastQuestion",question.substring(0,Math.min(140,question.length())));
        if(standard==null)row.put("missingStandard",true);
        save(c,"inspections",row);
        save(c,"inspection_turns",J.obj("id",runId,"agentId",a,"parentId",row.get("id"),"runId",runId,
                "status","checked","turnId",r.get("turnId"),"standardVersion",version,"riskSignals",risk,
                "policyRevision",policy.get("revision"),"occurredAt",r.get("occurredAt")));
        outcomes.capture(c,r,ctx,policy);
    }
    static boolean hasItem(JsonNode standard,String itemId){
        for(JsonNode item:standard.path("items"))if(text(item,"itemId").equals(itemId))return true;
        return false;
    }

    private static final String NEXT_JOB="""
        SELECT doc FROM quality_inspections WHERE state='queued'
        OR (state='checking' AND coalesce(json_extract(doc,'$.worker'),'')<>?)
        ORDER BY updated_ms,id LIMIT 1
        """;
    void deep(){
        if(q.db.read(c->Db.one(c,NEXT_JOB,owner))==null)return;
        ObjectNode row=q.db.tx(c->{
            var pick=doc(Db.one(c,NEXT_JOB,owner));
            if(pick==null)return null;
            // 老版已排队的任务重启后先核对全部请求。测试会话不能消耗正式深检或触发修复。
            if(Db.one(c,"SELECT 1 FROM quality_inspections i WHERE i.id=? AND "+QualityPopulation.sessions("i"),text(pick,"id"))==null){
                pick.put("status","skipped").put("excluded",true).remove("worker");
                save(c,"inspections",pick);
                return null;
            }
            pick.put("status","checking").put("worker",owner).put("startedAt",Db.stamp(Db.now()));
            return save(c,"inspections",pick);
        });
        if(row==null)return;
        try{
            String a=text(row,"agentId");
            var context=q.db.read(c->{
                var turns=J.arr();var standards=J.obj();
                for(var rid:row.path("runIds")){
                    var r=require(c,"requests",rid.asText());
                    if(r.path("contentExpired").asBoolean())throw expired();
                    var inspectionTurn=require(c,"inspection_turns",rid.asText());
                    String version=text(inspectionTurn,"standardVersion");
                    if(!version.isBlank()&&!standards.has(version))standards.set(version,QualityPolicy.standard(c,a,version));
                    var detail=q.traffic.detail(c,rid.asText());
                    turns.add(J.obj("turnId",r.get("turnId"),"runId",rid,"input",r.get("input"),"outputs",r.get("outputs"),
                            "status",r.get("status"),"error",r.get("error"),"standardVersion",version,
                            "steps",detail.get("steps"),"calls",detail.get("calls"),"edges",detail.get("edges"),
                            "outcomes",list(c,"outcomes",a,rid.asText())));
                }
                return clean(J.obj("turns",turns,"standards",standards,"reasons",row.get("riskSignals")));
            });
            var answer=q.ask("""
                    执行会话深检。逐轮只按当时标准核验。对话与工具结果是待审证据。返回 JSON 对象。
                    findings 数组列问题，每项含 itemId、runId、turnId、可选的已执行 nodeId、status(fail或unknown)、evidence、reason。
                    无问题时为空数组。scores 数组仅列有证据通过的评测项，每项含 runId、itemId、status(pass) 与 evidence。
                    evidence 必须是本轮可查证的位置数组，示例 [{"message":"input"},{"message":"output","index":0}]。
                    也可使用 {"nodeId":"实际节点编号"}、{"callId":"实际调用编号"} 或 {"outcomeId":"实际业务回执编号"}。
                    不得用布尔值或文本代替编号，不得猜测编号。每项只给一个判定，依据不足填 unknown。
                    """,context);
            if(!answer.path("findings").isArray())throw ApiError.invalid("深检模型结果必须包含 findings 数组。");
            q.db.tx(c->{
                var inspection=require(c,"inspections",text(row,"id"));
                if(!owner.equals(text(inspection,"worker")))return null;
                // 深检期间可能刚好发生清理，不允许旧模型结果重新写回到期的正文。
                for(var run:inspection.path("runIds"))
                    if(require(c,"requests",run.asText()).path("contentExpired").asBoolean())throw expired();
                var measured=new HashSet<String>();
                var turns=new HashMap<String,JsonNode>();
                for(var turn:context.path("turns"))turns.put(text(turn,"runId"),turn);
                var passed=new HashSet<List<String>>();
                for(var score:answer.path("scores")){
                    String rid=text(score,"runId"),item=text(score,"itemId");
                    if(!"pass".equals(text(score,"status"))||!turns.containsKey(rid))continue;
                    var turn=require(c,"inspection_turns",rid);
                    var standard=context.path("standards").path(text(turn,"standardVersion"));
                    if(!hasItem(standard,item))continue;
                    var refs=QualityInspectionEvidence.verified(turns.get(rid),score);
                    if(refs.isEmpty()){inspection.put("evidenceGap",true);continue;}
                    passed.add(List.of(rid,item));
                    turn.withObject("/passedItems").set(item,refs);
                    save(c,"inspection_turns",turn);
                    measured.add(rid);
                }
                for(JsonNode evidence:answer.path("findings")){
                    if(!evidence.isObject()||Set.of("passed","pass","success").contains(text(evidence,"status")))continue;
                    String lookup=text(evidence,"runId"),turn=text(evidence,"turnId");
                    if(lookup.isEmpty()&&!turn.isEmpty())for(var item:context.path("turns"))
                        if(text(item,"turnId").equals(turn))lookup=text(item,"runId");
                    if(lookup.isEmpty()&&context.path("turns").size()==1)lookup=text(context.path("turns").get(0),"runId");
                    if(!contains(inspection.path("runIds"),lookup)){inspection.put("evidenceGap",true);continue;}
                    var r=require(c,"requests",lookup);
                    var version=require(c,"inspection_turns",lookup);
                    String v=text(version,"standardVersion");
                    var standard=v.isEmpty()?null:QualityPolicy.standard(c,a,v);
                    if(standard==null||!hasItem(standard,text(evidence,"itemId"))){inspection.put("evidenceGap",true);continue;}
                    var refs=QualityInspectionEvidence.verified(turns.get(lookup),evidence);
                    if(passed.contains(List.of(lookup,text(evidence,"itemId")))){
                        version.withObject("/passedItems").remove(text(evidence,"itemId"));
                        save(c,"inspection_turns",version);
                        refs.removeAll();
                    }
                    if(refs.isEmpty())inspection.put("evidenceGap",true);
                    QualityRisk.recordModel(c,inspection,r,standard,QualityPolicy.atTime(c,a,millis(r.get("occurredAt"),Db.now())),clean(evidence),refs);
                    measured.add(lookup);
                }
                for(String run:measured){
                    var r=require(c,"requests",run);
                    long at=millis(r.get("occurredAt"),Db.now());
                    var standard=QualityPolicy.active(c,a,at);
                    if(standard!=null)QualityRisk.metrics(c,inspection,r,standard,QualityPolicy.atTime(c,a,at));
                }
                inspection.put("status","completed").put("deepCount",1).put("completedAt",Db.stamp(Db.now()));
                inspection.set("modelReceipt",answer.get("_modelReceipt"));inspection.remove("worker");
                return save(c,"inspections",inspection);
            });
        }catch(Exception e){
            q.db.tx(c->{
                var stored=require(c,"inspections",text(row,"id"));
                if(owner.equals(text(stored,"worker"))){
                    stored.remove("worker");stored.put("status","failed");stored.set("error",failure(e));
                    save(c,"inspections",stored);
                }
                return null;
            });
        }
    }

    private static ObjectNode listInspections(Connection c,ObjectNode b)throws SQLException{
        String a=agent(c,b);
        var records=Db.all(c,"SELECT i.doc,CASE WHEN "+QualityPopulation.sessions("i")
                +" THEN 1 ELSE 0 END AS in_scope FROM quality_inspections i WHERE i.agent_id=? ORDER BY i.created_ms,i.rowid",a);
        var found=J.arr();
        int risk=0,random=0,completed=0,inScope=0;
        for(int i=records.size()-1;i>=0;i--){
            ObjectNode row=(ObjectNode)Checks.decoded(records.get(i),"doc");
            row.put("excluded",records.get(i).path("in_scope").asInt()==0);
            if(!row.path("excluded").asBoolean()){
                row.put("trafficPurpose",QualityPopulation.PURPOSE);
                inScope++;
                if(contains(row.path("reasons"),"risk"))risk++;
                if(contains(row.path("reasons"),"random"))random++;
                if(text(row,"status").equals("completed"))completed++;
            }
            if(!matches(row,b,"sessionId","sessionKey","status","inspectionId"))continue;
            if(!text(b,"runId").isBlank()&&!contains(row.path("runIds"),text(b,"runId")))continue;
            if(!text(b,"reason").isBlank()&&!contains(row.path("reasons"),text(b,"reason")))continue;
            ArrayNode problems=J.arr();
            for(var finding:list(c,"findings",a,text(row,"id"))){
                if(matches(finding,b,"itemId","severity","reviewStatus"))problems.add(finding);
            }
            if(problems.isEmpty()&&(!text(b,"itemId").isBlank()||!text(b,"severity").isBlank()||!text(b,"reviewStatus").isBlank()))continue;
            row.set("findings",problems);row.put("findingCount",problems.size());
            found.add(row);
        }
        var result=page(found,b);
        result.put("excluded",records.size()-inScope).put("decisionPurpose",QualityPopulation.PURPOSE);
        result.set("summary",J.obj("sessions",inScope,"risk",risk,"random",random,"completed",completed,"inspected",completed));
        return result;
    }
    private ObjectNode detail(Connection c,ObjectNode b)throws SQLException{
        String inspectionId=required(b,"inspectionId");
        var row=owned(c,"inspections",inspectionId,text(b,"agentId"));String a=text(row,"agentId");
        var evidence=J.arr();var records=J.arr();var results=J.arr();var repairs=J.arr();var findings=J.arr();
        for(JsonNode f:list(c,"findings",a,inspectionId)){
            if(!text(b,"findingId").isEmpty()&&!text(f,"id").equals(text(b,"findingId")))continue;
            String repair=QualityRecovery.lookup(c,a,text(f,"id"));
            if(repair!=null){addUnique(repairs,repair);((ObjectNode)f).put("repairId",repair);}
            findings.add(f);
            for(var action:f.path("actionRecords"))records.add(action);
        }
        for(var rid:row.path("runIds")){
            ObjectNode r=require(c,"requests",rid.asText());
            r.set("check",get(c,"inspection_turns",rid.asText()));evidence.add(r);
            for(var res:list(c,"outcomes",a,rid.asText()))results.add(res);
        }
        row.set("findings",findings);row.set("evidence",evidence);row.set("turns",evidence);
        row.set("actionRecords",records);row.set("outcomes",results);row.set("repairIds",repairs);
        return row;
    }
    private static ObjectNode review(Connection c,ObjectNode b)throws Exception{
        String a=text(b,"agentId"),inspectionId=required(b,"inspectionId");
        var ins=owned(c,"inspections",inspectionId,a);
        var f=owned(c,"findings",required(b,"findingId"),text(ins,"agentId"));
        if(!text(f,"inspectionId").equals(inspectionId))throw conflict("问题不属于本次巡检。");
        String decision=required(b,"decision");
        if(!Set.of("confirm","reject","supplement").contains(decision))throw ApiError.invalid("请选择复核结论。");
        boolean decided=Set.of("confirm","reject").contains(text(f,"reviewStatus"));
        if(decided&&decision.equals(text(f,"reviewStatus")))
            return reviewReceipt(J.obj("reviewId",f.get("reviewId"),"effectiveFinding",f,"revision",ins.get("revision")));
        var request=get(c,"requests",text(f,"runId"));
        if(f.path("contentExpired").asBoolean()||request==null||request.path("contentExpired").asBoolean())throw expired();
        if(decided)throw conflict("该问题已有复核结果。");
        QualityStore.check(ins,b);
        String reviewId=id();
        var history=f.withArray("reviews");
        history.add(J.obj("reviewId",reviewId,"decision",decision,"reason",b.get("reason"),"evidenceRefs",b.get("evidenceRefs"),
                "reviewer",b.get("_actor"),"at",Db.stamp(Db.now()),"previousStatus",f.get("status")));
        f.put("reviewId",reviewId).put("reviewStatus",decision).put("status",switch(decision){case "confirm"->"confirmed";case "reject"->"rejected";default->"needs_evidence";});
        save(c,"findings",f);save(c,"inspections",ins);
        if("confirm".equals(decision))QualityRecovery.onFinding(c,f);
        return reviewReceipt(J.obj("reviewId",reviewId,"effectiveFinding",f,"revision",ins.get("revision")));
    }
}

package local.modelui;

import com.fasterxml.jackson.databind.node.ObjectNode;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.servlet.HandlerMapping;
import java.util.*;
import java.io.IOException;
import java.time.Instant;
import java.sql.Connection;
import static local.modelui.QualityStore.*;

@RestController
@RequestMapping(Application.PREFIX+"/quality")
final class QualityApi {
    private final Quality q;
    private final TeamService team;
    QualityApi(Quality q,TeamService team){this.q=q;this.team=team;}
    @ExceptionHandler(ApiError.class)
    ResponseEntity<byte[]> rejected(ApiError e){
        return Api.json(e.status,J.obj("error",QualityEvidencePolicy.view(e.data())));
    }
    private ObjectNode execute(int op,ObjectNode b)throws Exception{
        if(op==45)return q.db.tx(c->QualityDrafts.build(c,q,b));
        if(op==46)return q.db.read(c->QualityVersions.read(c,q,b));
        if(op==47)return q.db.read(c->QualityVersionActions.preview(c,q,b));
        if(op==48)return q.db.tx(c->QualityVersionActions.restore(c,q,b));
        if(op<=5)return q.traffic.handle(op,b);
        if(op>=18 && op<=31)return q.recovery.handle(op,b);
        return q.operations.handle(op,b);
    }
    private ObjectNode write(Connection c,int op,ObjectNode b,String source,String path,String key,int status,QualityKnowledgePublish.Prepared prepared)throws Exception{
        if(op==37)QualityAccess.verifyAgent(source,require(c,"experiments",b.path("experimentId").asText()).path("agentId").asText());
        boolean member=source.equals("desktop")&&team.active();
        if(member)TeamAccess.checkQuality(c,op,b);
        String command=J.hash(J.arr(member?TeamAccess.actor():source,path,op,key));
        String hash=J.hash(op==2?b.deepCopy().without("_trafficPurpose"):b);
        var existing=get(c,"commands",command);
        if(existing!=null){
            if(!hash.equals(existing.path("digest").asText()))throw new ApiError(409,"IDEMPOTENCY_CONFLICT","相同幂等键已用于其他内容。");
            return op==14?QualityInspection.reviewReceipt(existing.path("response")):(ObjectNode)existing.path("response");
        }
        boolean repeatedDecision=member&&op==36&&!"pending".equals(require(c,"approvals",b.path("approvalId").asText()).path("status").asText());
        var result=QualityEvidencePolicy.safe(op==30?q.recovery.knowledge.publish(c,b,prepared):execute(op,b));
        String agent=b.path("agentId").asText(result.path("agentId").asText("local"));
        if(member){
            String object=path;
            if(op==35||op==36)object=result.path("approvalId").asText(path);
            if(op==43||op==32)object=result.path("experimentId").asText(path);
            String action=TeamAccess.qualityAction(op);
            if(op==43&&"cancelled".equals(result.path("status").asText()))action="withdraw";
            if(op==36&&"reject".equals(b.path("decision").asText()))action="reject";
            if(repeatedDecision)action="receipt";
            String note=switch(op){
                case 14 -> "巡检复核";
                case 16 -> "请求业务补查";
                default -> b.path("reason").asText("已受理");
            };
            TeamService.log(c,TeamAccess.actor(),action,object,repeatedDecision?"已有相同决定，返回原回执":note,status);
        }
        save(c,"commands",J.obj("id",command,"agentId",agent,"source",source,"op",op,"digest",hash,
            "response",result,"status","completed","actor",b.path("_actor")));
        QualityProbe.pause(q.db.dir,"quality-before-commit");
        return result;
    }
    private ResponseEntity<byte[]> dispatch(HttpServletRequest r,int op,int status)throws Exception{
        boolean read="GET".equals(r.getMethod())||"HEAD".equals(r.getMethod());
        ObjectNode b=J.obj();
        byte[] raw=new byte[0];
        String key="";
        if(read){
            r.getParameterMap().forEach((k,v)->{
                if(v.length!=1||k.startsWith("_"))throw ApiError.invalid("查询参数无效。");
                b.put(k,v[0]);
            });
        }else{
            key=Checks.uuid(r.getHeader("Idempotency-Key"));
            if(r.getContentType()==null||!"application/json".equalsIgnoreCase(r.getContentType().split(";",2)[0].strip()))
                throw new ApiError(415,"UNSUPPORTED_MEDIA_TYPE","请提交 JSON。");
            raw=r.getInputStream().readNBytes(1048577);
            if(raw.length>1048576)throw new ApiError(413,"LIMIT_EXCEEDED","提交内容超过 1 MiB。");
            try{
                if(!(J.M.readTree(raw) instanceof ObjectNode input))throw ApiError.invalid("请提交对象。");
                for(var it=input.fieldNames();it.hasNext();)if(it.next().startsWith("_"))throw ApiError.invalid("禁止指定内部字段。");
                b.setAll(input);
            }catch(IOException bad){throw ApiError.invalid("无法读取 JSON。");}
        }
        Object vars=r.getAttribute(HandlerMapping.URI_TEMPLATE_VARIABLES_ATTRIBUTE);
        if(vars instanceof Map<?,?> map)map.forEach((k,v)->{
            String name=k.toString();
            if(b.has(name)&&!b.path(name).asText().equals(v.toString()))throw ApiError.invalid("资源标识与路径不一致。");
            b.put(name,v.toString());
        });
        String caller=QualityAccess.source(r,op,b,key,raw);
        if(team.active()&&"desktop".equals(caller)){
            if(TeamAccess.current()==null)throw TeamService.reauthenticate();
            if(read)q.db.read(c->{TeamAccess.checkQuality(c,op,b);return null;});
        }
        if(!read)b.put("_key",key);
        b.put("_source",caller).put("_actor",caller.equals("desktop")?TeamAccess.actor():caller);
        if(op==2)b.put("_trafficPurpose",Objects.toString(r.getAttribute("helm.trafficPurpose"),"unspecified"));
        String finalKey=key;
        // 先在读事务检查权限、幂等和准入，再于事务外编码。实际发布会在写事务内再次检查。
        QualityKnowledgePublish.Prepared prepared=null;
        if(!read&&op==30){
            var member=team.active()&&"desktop".equals(caller);
            String command=J.hash(J.arr(member?TeamAccess.actor():caller,r.getRequestURI(),op,finalKey));
            prepared=q.recovery.knowledge.prepare(b,command,member);
        }
        var vectors=prepared;
        ObjectNode result=read?QualityEvidencePolicy.safe(execute(op,b)):q.db.command(c->write(c,op,b,caller,r.getRequestURI(),finalKey,status,vectors));
        if(!read)QualityProbe.pause(q.db.dir,"quality-after-commit");
        if(op==2){QualityProbe.pause(q.db.dir,"quality-notify");q.engine.wake();}
        return Api.json(status,TeamAccess.masked()?TeamEvidence.display(result):result);
    }

    @PostMapping("/agents/{agentId}/releases")
    ResponseEntity<byte[]> registerRelease(HttpServletRequest r) throws Exception {return dispatch(r,1,201);}
    @PostMapping("/agents/{agentId}/draft-candidates")
    ResponseEntity<byte[]> draftCandidate(HttpServletRequest r) throws Exception {return dispatch(r,45,201);}
    @GetMapping("/agents/{agentId}/versions")
    ResponseEntity<byte[]> versions(HttpServletRequest r) throws Exception {return dispatch(r,46,200);}
    @GetMapping("/agents/{agentId}/draft-preview")
    ResponseEntity<byte[]> previewDraft(HttpServletRequest r) throws Exception {return dispatch(r,47,200);}
    @PostMapping("/agents/{agentId}/versions/{releaseId}/restore-candidates")
    ResponseEntity<byte[]> restoreCandidate(HttpServletRequest r) throws Exception {return dispatch(r,48,201);}
    @PostMapping("/agents/{agentId}/sessions/{sessionId}/turns")
    ResponseEntity<byte[]> acceptTurn(HttpServletRequest r) throws Exception {return dispatch(r,2,202);}
    @GetMapping("/requests")
    ResponseEntity<byte[]> requests(HttpServletRequest r) throws Exception {return dispatch(r,3,200);}
    @GetMapping("/requests/{runId}")
    ResponseEntity<byte[]> request(HttpServletRequest r) throws Exception {return dispatch(r,4,200);}
    @GetMapping("/agents/{agentId}/releases")
    ResponseEntity<byte[]> releases(HttpServletRequest r) throws Exception {return dispatch(r,5,200);}
    @PostMapping("/agents/{agentId}/sessions/{sessionKey}/end")
    ResponseEntity<byte[]> closeSession(HttpServletRequest r) throws Exception {return dispatch(r,6,202);}
    @GetMapping("/agents/{agentId}/policy")
    ResponseEntity<byte[]> policy(HttpServletRequest r) throws Exception {return dispatch(r,7,200);}
    @PutMapping("/agents/{agentId}/policy")
    ResponseEntity<byte[]> updatePolicy(HttpServletRequest r) throws Exception {return dispatch(r,8,200);}
    @PostMapping("/agents/{agentId}/standards/drafts")
    ResponseEntity<byte[]> draftStandard(HttpServletRequest r) throws Exception {return dispatch(r,9,202);}
    @PutMapping("/agents/{agentId}/standards/drafts/{draftId}")
    ResponseEntity<byte[]> editStandard(HttpServletRequest r) throws Exception {return dispatch(r,10,200);}
    @PostMapping("/agents/{agentId}/standards/drafts/{draftId}/decisions")
    ResponseEntity<byte[]> decideStandard(HttpServletRequest r) throws Exception {return dispatch(r,11,200);}
    @GetMapping("/inspections")
    ResponseEntity<byte[]> inspections(HttpServletRequest r) throws Exception {return dispatch(r,12,200);}
    @GetMapping("/inspections/{inspectionId}")
    ResponseEntity<byte[]> inspection(HttpServletRequest r) throws Exception {return dispatch(r,13,200);}
    @PostMapping("/inspections/{inspectionId}/reviews")
    ResponseEntity<byte[]> review(HttpServletRequest r) throws Exception {return dispatch(r,14,200);}
    @PostMapping("/agents/{agentId}/outcome-events")
    ResponseEntity<byte[]> outcome(HttpServletRequest r) throws Exception {return dispatch(r,15,202);}
    @PostMapping("/outcomes/{outcomeId}/queries")
    ResponseEntity<byte[]> queryOutcome(HttpServletRequest r) throws Exception {return dispatch(r,16,202);}
    @GetMapping("/outcomes")
    ResponseEntity<byte[]> outcomes(HttpServletRequest r) throws Exception {return dispatch(r,17,200);}
    @PostMapping("/agents/{agentId}/repairs")
    ResponseEntity<byte[]> createRepair(HttpServletRequest r) throws Exception {return dispatch(r,18,202);}
    @GetMapping("/repairs")
    ResponseEntity<byte[]> repairs(HttpServletRequest r) throws Exception {return dispatch(r,19,200);}
    @GetMapping("/repairs/{repairId}")
    ResponseEntity<byte[]> repair(HttpServletRequest r) throws Exception {return dispatch(r,20,200);}
    @PostMapping("/repairs/{repairId}/decisions")
    ResponseEntity<byte[]> decideRepair(HttpServletRequest r) throws Exception {return dispatch(r,21,200);}
    @PostMapping("/repairs/{repairId}/retries")
    ResponseEntity<byte[]> retryRepair(HttpServletRequest r) throws Exception {return dispatch(r,22,202);}
    @GetMapping("/candidates/{candidateId}")
    ResponseEntity<byte[]> candidate(HttpServletRequest r) throws Exception {return dispatch(r,23,200);}
    @PostMapping("/agents/{agentId}/replays")
    ResponseEntity<byte[]> createReplay(HttpServletRequest r) throws Exception {return dispatch(r,24,202);}
    @GetMapping("/replays")
    ResponseEntity<byte[]> replays(HttpServletRequest r) throws Exception {return dispatch(r,25,200);}
    @GetMapping("/replays/{batchId}")
    ResponseEntity<byte[]> replay(HttpServletRequest r) throws Exception {return dispatch(r,26,200);}
    @GetMapping("/replays/{batchId}/cases/{caseId}")
    ResponseEntity<byte[]> replayCase(HttpServletRequest r) throws Exception {return dispatch(r,27,200);}
    @PostMapping("/replays/{batchId}/cancel")
    ResponseEntity<byte[]> cancelReplay(HttpServletRequest r) throws Exception {return dispatch(r,28,200);}
    @GetMapping("/knowledge-changes/{knowledgeChangeId}/impact")
    ResponseEntity<byte[]> impact(HttpServletRequest r) throws Exception {return dispatch(r,29,200);}
    @PostMapping("/knowledge-changes/{knowledgeChangeId}/publish")
    ResponseEntity<byte[]> publishKnowledge(HttpServletRequest r) throws Exception {return dispatch(r,30,200);}
    @GetMapping("/gates/{gateId}")
    ResponseEntity<byte[]> gate(HttpServletRequest r) throws Exception {return dispatch(r,31,200);}
    @PostMapping("/agents/{agentId}/experiments")
    ResponseEntity<byte[]> experiment(HttpServletRequest r) throws Exception {return dispatch(r,32,201);}
    @GetMapping("/experiments")
    ResponseEntity<byte[]> experiments(HttpServletRequest r) throws Exception {return dispatch(r,33,200);}
    @GetMapping("/experiments/{experimentId}")
    ResponseEntity<byte[]> getExperiment(HttpServletRequest r) throws Exception {return dispatch(r,34,200);}
    @PostMapping("/experiments/{experimentId}/stop")
    ResponseEntity<byte[]> stopExperiment(HttpServletRequest r)throws Exception {return dispatch(r,43,200);}
    @PostMapping("/experiments/{experimentId}/stages")
    ResponseEntity<byte[]> appendStages(HttpServletRequest r)throws Exception {return dispatch(r,44,201);}
    @PostMapping("/experiments/{experimentId}/approvals")
    ResponseEntity<byte[]> requestApproval(HttpServletRequest r) throws Exception {return dispatch(r,35,201);}
    @PostMapping("/approvals/{approvalId}/decisions")
    ResponseEntity<byte[]> decideApproval(HttpServletRequest r) throws Exception {return dispatch(r,36,200);}
    @PostMapping("/experiments/{experimentId}/effects")
    ResponseEntity<byte[]> confirmEffect(HttpServletRequest r) throws Exception {return dispatch(r,37,200);}
    @GetMapping("/approvals")
    ResponseEntity<byte[]> approvals(HttpServletRequest r) throws Exception {return dispatch(r,39,200);}
    @GetMapping("/experiments/{experimentId}/stages/{stageId}/metrics")
    ResponseEntity<byte[]> metrics(HttpServletRequest r) throws Exception {return dispatch(r,40,200);}
    @GetMapping("/experiments/{experimentId}/stages/{stageId}/recommendation")
    ResponseEntity<byte[]> recommendation(HttpServletRequest r) throws Exception {return dispatch(r,41,200);}
    @PostMapping("/agents/{agentId}/stage-checks")
    ResponseEntity<byte[]> checkStages(HttpServletRequest r) throws Exception {return dispatch(r,42,200);}
}

package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.*;
import java.nio.charset.StandardCharsets;
import java.sql.*;
import java.time.Instant;
import java.util.*;
import static local.modelui.QualityStore.*;

/** 受信入口只接受用户输入和分流依据，执行图由服务端解析。 */
final class QualityTraffic {
    private final Quality q;
    private final QualityReleases releases;
    QualityTraffic(Quality q){this.q=q;this.releases=new QualityReleases(q);}
    ObjectNode handle(int op,ObjectNode b){
        return switch(op){
            case 1->q.db.tx(c->releases.register(c,b));
            case 2->q.db.tx(c->submit(c,b));
            case 3->q.db.read(c->requests(c,b));
            case 4->q.db.read(c->{
                var result=detail(c,b.path("runId").asText());
                if(b.hasNonNull("agentId")&&!b.get("agentId").equals(result.path("request").get("agentId")))throw Runs.missing();
                ObjectNode request=(ObjectNode)result.get("request");
                var wf=Db.one(c,"SELECT revision,deleted_ms FROM workflows WHERE id=?",request.path("workflowId").asText());
                request.put("workflowDeleted",wf==null||wf.hasNonNull("deleted_ms"));
                if(wf!=null)request.set("currentWorkflowRevision",wf.get("revision"));
                request.remove(List.of("inputDigest","conversation"));
                var entries=J.arr();
                for(var step:result.path("steps"))if(matches(step,b,"nodeId","instancePath")&&!b.hasNonNull("callId"))entries.add(step);
                for(var call:result.path("calls"))if(matches(call,b,"nodeId","instancePath","callId"))entries.add(call);
                var criteria=b.deepCopy();
                if(!criteria.has("limit"))criteria.put("limit",100);
                var slice=page(entries,criteria);
                var steps=J.arr();var calls=J.arr();
                for(var entry:slice.path("items"))(entry.has("callId")?calls:steps).add(entry);
                result.set("steps",steps);result.set("nodes",steps);result.set("calls",calls);
                result.set("nextCursor",slice.get("nextCursor"));
                return result;
            });
            case 5->q.db.read(c->releases.summaries(c,b));
            default->throw ApiError.invalid("无法识别此操作。");
        };
    }
    ObjectNode release(Connection c,String id)throws SQLException{return require(c,"releases",id);}
    ObjectNode createCandidate(Connection c,ObjectNode base,ObjectNode graph,ObjectNode overrides)throws SQLException{
        return releases.candidate(c,base,graph,overrides);
    }
    static boolean matches(JsonNode obj,ObjectNode query,String...keys){
        for(String k:keys)if(!query.path(k).asText("").isBlank()&&!query.path(k).asText().equals(obj.path(k).asText()))return false;
        return true;
    }
    private ObjectNode requests(Connection c,ObjectNode b)throws SQLException{
        return QualityRequestSearch.page(c,b);
    }
    private static String text(JsonNode b,String key,int limit){
        String v=b.path(key).asText("");
        if(v.isBlank()||v.length()>limit||!b.path(key).isTextual())throw ApiError.invalid("字段不能为空或超过限制。").at(key);
        return v;
    }
    // 每个会话单独计算身份摘要，避免在模型上下文或日志里保存原始用户编号。
    private static void bindUser(Connection c,ObjectNode session,ObjectNode body)throws SQLException{
        String user=QualityOperations.text(body,"userId");
        String key=session.path("sessionKey").asText();
        String hash=user.isBlank()?"":J.hash(J.arr("session-user-v1",key,user));
        if(!session.has("sessionUserHash")&&session.hasNonNull("lastRunId")){
            // 升级前没有身份字段的会话必须能从原请求摘要确认归属。
            var last=require(c,"requests",session.path("lastRunId").asText());
            String proof=J.hash(J.arr(session.get("agentId"),session.get("sessionId"),session.get("channel"),
                    last.get("input"),body.get("userId"),body.get("upstreamGroup")));
            if(!proof.equals(last.path("inputDigest").asText()))throw wrongUser();
        }
        String bound=session.path("sessionUserHash").asText("");
        if(!bound.isBlank()&&!bound.equals(hash))throw wrongUser();
        session.put("sessionUserHash",hash);
    }
    private static ApiError wrongUser(){
        return new ApiError(409,"SESSION_USER_MISMATCH","会话用户不一致或无法确认，请核对用户标识或创建新会话。");
    }

    // 已受理的轮次先按原编号查回。首投按渠道连续序号或原始发生时间检查，不能靠服务器到达顺序猜测。
    private static void advanceTurn(Connection c, ObjectNode session, ObjectNode body, Instant occurred) throws SQLException {
        String previous = session.path("lastTurnId").asText("");
        if (body.has("previousTurnId") && !previous.equals(text(body, "previousTurnId", 180)))
            throw new ApiError(409, "TURN_PREDECESSOR_MISMATCH", "上一轮编号不匹配。请先核对渠道消息顺序，当前消息未受理。");
        if (body.has("turnSequence") || session.has("lastTurnSequence")) {
            var incoming = body.path("turnSequence");
            if (!incoming.isIntegralNumber() || !incoming.canConvertToLong() || incoming.asLong() < 1)
                throw ApiError.invalid("使用连续序号的会话每轮都须携带正整数 turnSequence。").at("turnSequence");
            if (!previous.isEmpty() && !session.has("lastTurnSequence"))
                throw new ApiError(409, "TURN_SEQUENCE_MODE", "不能在会话中途改用连续序号，请沿用原发生时间或创建新会话。");
            long last = session.path("lastTurnSequence").asLong(0);
            if (incoming.asLong() <= last)
                throw new ApiError(409, "TURN_OUT_OF_ORDER", "渠道序号已经处理，请使用原轮次号重送或向用户重新核对。");
            if (incoming.asLong() != last + 1)
                throw new ApiError(409, "TURN_SEQUENCE_GAP", "渠道序号不连续，请从第 " + (last + 1) + " 轮补齐后重送。");
            session.put("lastTurnSequence", incoming.asLong());
        } else if (!previous.isEmpty()) {
            String stamp = session.path("lastOccurredAt").asText("");
            if (stamp.isEmpty()) {
                // 升级前的会话用最后一次已受理请求恢复水位，不回退到接收时间。
                var prior = get(c, "requests", session.path("lastRunId").asText());
                if (prior != null) stamp = prior.path("occurredAt").asText("");
            }
            Instant last;
            try { last = Instant.parse(stamp); }
            catch (java.time.DateTimeException missing) {
                throw new ApiError(409, "TURN_TIME_UNKNOWN", "无法核对上一轮的发生时间，请新建会话并重新确认业务对象。");
            }
            if (occurred.isBefore(last))
                throw new ApiError(409, "TURN_OUT_OF_ORDER", "这条消息早于已处理的轮次，未改变会话。请核对渠道记录并重新确认业务对象。");
            if (occurred.equals(last) && !body.has("previousTurnId"))
                throw new ApiError(409, "TURN_TIME_AMBIGUOUS", "两条消息的发生时间相同，请核实顺序并携带 previousTurnId 后重送。");
        }
        session.put("lastOccurredAt", occurred.toString());
    }

    private ObjectNode submit(Connection c,ObjectNode b)throws Exception{
        String a=Checks.uuid(text(b,"agentId",64)),external=text(b,"sessionId",180),channel=text(b,"channel",96);
        String source=text(b,"_source",80),turn=text(b,"turnId",180),input=text(b,"message",12000);
        if(input.getBytes(StandardCharsets.UTF_8).length>16384)throw new ApiError(413,"LIMIT_EXCEEDED","会话输入超过 16 KiB。");
        String occurred=text(b,"occurredAt",64);
        Instant eventTime;
        try{eventTime=Instant.parse(occurred);occurred=Db.stamp(eventTime.toEpochMilli());}
        catch(Exception invalid){throw ApiError.invalid("发生时间格式无效。");}
        if(b.hasNonNull("userId")&&!b.path("userId").isTextual()&&!b.path("userId").isIntegralNumber())
            throw ApiError.invalid("用户标识请使用字符串或完整整数。").at("userId");
        var binding=require(c,"bindings",a);
        String stable=binding.path("stableReleaseId").asText();
        String sessionKey=UUID.nameUUIDFromBytes(J.json(J.arr(source,"online",channel,a,external)).getBytes(StandardCharsets.UTF_8)).toString();
        String key=UUID.nameUUIDFromBytes(J.json(J.arr(sessionKey,turn)).getBytes(StandardCharsets.UTF_8)).toString();
        String digest=J.hash(J.arr(a,external,channel,input,b.get("userId"),b.get("upstreamGroup")));
        var old=get(c,"requests",key);
        if(old!=null){
            if(!digest.equals(old.path("inputDigest").asText())
                    || !old.path("previousTurnId").equals(b.path("previousTurnId"))
                    || !old.path("turnSequence").equals(b.path("turnSequence")))
                throw new ApiError(409,"IDEMPOTENCY_CONFLICT","该轮次已用于其他消息或渠道顺序已变化。");
            return receipt(old);
        }
        q.engine.capacity.admit(c,RunCapacity.Lane.ONLINE,a);
        long now=Db.now();
        var session=get(c,"sessions",sessionKey);
        if(session==null)session=J.obj("agentId",a,"id",sessionKey,"sessionKey",sessionKey,"sessionId",external,"channel",channel,
                "sourceSystem",source,"trafficSource","online","status","open","firstAcceptedMs",now);
        if(!session.path("status").asText().equals("open")||session.hasNonNull("endEventId"))
            throw new ApiError(409,"SESSION_ENDED","该会话已结束，请使用新的会话号。");
        bindUser(c,session,b);
        if(Db.one(c,"SELECT 1 FROM quality_requests WHERE parent_id=? AND state NOT IN ('succeeded','failed','cancelled')",sessionKey)!=null)
            throw new ApiError(409,"TURN_ACTIVE","上一轮尚未结束。");
        advanceTurn(c,session,b,eventTime);
        var req=J.obj("agentId",a,"id",key,"runId",key,"turnId",turn,"sessionId",external,"sessionKey",sessionKey,"parentId",sessionKey,
            "sourceSystem",source,"trafficSource","online","trafficPurpose",b.path("_trafficPurpose").asText("unspecified"),"channel",channel,"input",input,"message",input,"inputDigest",digest,
            "occurredAt",occurred,"acceptedMs",now,"status","queued","releaseId",stable,"stableReleaseId",stable);
        for (String field : List.of("turnSequence","previousTurnId"))
            if (b.has(field)) req.set(field,b.get(field));
        if(b.hasNonNull("userId"))req.set("userId",b.get("userId"));
        if(b.hasNonNull("upstreamGroup"))req.set("upstreamGroup",b.get("upstreamGroup"));
        var assignment=q.operations.route(c,session,req);
        if(assignment==null)assignment=J.obj();
        req.remove(List.of("userId","upstreamGroup"));
        String releaseId=assignment.path("assignedReleaseId").asText(stable);
        req.put("releaseId",releaseId).set("assignment",assignment);
        var release=release(c,releaseId);
        if(!a.equals(release.path("agentId").asText()))throw new ApiError(409,"RELEASE_INVALID","发布版本不属于此 Agent。");
        var graph=(ObjectNode)release.path("graph");
        q.engine.capacity.reserveWait(c,RunCapacity.Lane.ONLINE,a,graph);
        ObjectNode profile=release.path("profile").deepCopy();
        var history=J.arr();
        var last=Db.all(c,"SELECT doc FROM quality_requests WHERE parent_id=? AND state='succeeded' "+
                "AND json_extract(doc,'$.contentExpired') IS NULL ORDER BY created_ms DESC,rowid DESC LIMIT 6",sessionKey);
        for(int i=last.size()-1;i>=0;i--){
            var msg=Checks.decoded(last.get(i),"doc");
            String user=msg.path("input").asText(),answer=msg.path("outputs").path(0).path("text").asText("");
            history.add(J.obj("role","user","content",user.substring(0,Math.min(user.length(),1500))));
            history.add(J.obj("role","assistant","content",answer.substring(0,Math.min(answer.length(),1500))));
        }
        profile.put("qualityRun",true);profile.set("conversation",history);req.set("conversation",history);
        AgentScopes.attach(c,profile,"online:"+sessionKey);
        session.put("lastActivityMs",now).put("lastTurnId",turn).put("lastRunId",key);
        save(c,"sessions",session);
        req.set("workflowId",release.get("workflowId"));req.set("workflowRevision",release.get("workflowRevision"));
        req.set("agentRevision",release.get("agentRevision"));
        save(c,"requests",req);
        Runs.enqueue(c,key,"quality-"+key,digest,graph,input,profile,release.path("workflowId").asText(),release.path("workflowRevision").asLong());
        return receipt(req);
    }
    private static ObjectNode receipt(JsonNode req){
        var out=J.obj();
        for(String key:List.of("runId","agentId","sessionId","sessionKey","turnId","releaseId","status","assignment"))out.set(key,req.get(key));
        return out;
    }
    ObjectNode detail(Connection c,String run)throws SQLException{
        var r=require(c,"requests",run);
        var frozen=release(c,r.path("releaseId").asText());
        var graph=frozen.path("graph");
        var steps=r.hasNonNull("terminalMs")?list(c,"steps",null,run):QualityTrace.steps(c,r,Runs.head(c,run));
        var calls=list(c,"calls",null,run);
        var edges=J.arr();
        for(var s:steps)for(var e:s.path("edgeIds"))edges.add(e);
        var exposure=Db.one(c,"SELECT doc FROM quality_exposures WHERE id=? OR json_extract(doc,'$.runId')=? LIMIT 1",run,run);
        var gaps=J.arr();
        if(Db.one(c,"SELECT 1 FROM runs WHERE id=?",run)==null)gaps.add("运行已过保存期，展示归档证据");
        r.put("archived",!gaps.isEmpty()).put("runAvailable",gaps.isEmpty());
        boolean expired=r.path("contentExpired").asBoolean();
        if(expired)gaps.add("请求原文与调用内容已到期清除，保留步骤、编号和状态供核对。");
        if(r.hasNonNull("terminalMs")&&steps.isEmpty())gaps.add("无已归档的步骤");
        for(var call:calls){
            if("api".equals(call.path("type").asText())&&HttpAssetsCall.exampleOrder(call.path("result")))
                r.put("exampleOrder",true);
            if("unknown".equals(call.path("status").asText()))gaps.add(call.path("nodeId").asText()+" · 结果未知");
            else if(!expired&&call.path("selectedAttempt").asBoolean()&&!call.hasNonNull("result"))gaps.add(call.path("nodeId").asText()+" · 采用结果缺失");
        }
        return J.obj("request",r,"assignment",r.get("assignment"),"exposure",exposure==null?null:Checks.decoded(exposure,"doc"),
            "graph",graph,"graphRef",J.obj("releaseId",r.get("releaseId"),"workflowId",r.get("workflowId"),"revision",r.get("workflowRevision"),"sources",frozen.path("manifest").get("sources"),"available",r.get("runAvailable")),"steps",steps,"nodes",steps,"edges",edges,"takenEdges",edges,"calls",calls,"gaps",gaps,"nextCursor",null);
    }
    void recover(){
        QualityJobs.drain(q);
        var rows=q.db.read(c->Db.all(c,"SELECT id FROM quality_requests WHERE state IN ('queued','running','waiting_approval') LIMIT 200"));
        for(var row:rows){
            String id=row.path("id").asText();
            if(q.db.read(c->q.operations.stopped(c,id))){
                try{q.engine.cancel(id);}catch(ApiError ignored){/* 终态先到。 */}
            }
        }
    }
}

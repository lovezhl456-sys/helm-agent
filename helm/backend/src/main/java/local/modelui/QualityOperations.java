package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.*;
import java.sql.*;
import java.time.Instant;
import java.util.*;
import static local.modelui.QualityStore.*;

/** 运营入口。需要网络的任务只在持久化领取后执行。 */
final class QualityOperations {
    private final Quality q;
    private final QualityInspection inspection;
    private final QualityOutcomes outcomes;
    private final QualityExperiments experiments;

    QualityOperations(Quality q) {
        this.q=q;
        outcomes=new QualityOutcomes(q);
        inspection=new QualityInspection(q,outcomes);
        experiments=new QualityExperiments(q);
    }

    ObjectNode handle(int op,ObjectNode b) throws Exception {
        return switch(op){
            case 6,12,13,14 -> inspection.handle(op,b);
            case 7,8,9,10,11 -> QualityPolicy.handle(q,op,b);
            case 15,16,17 -> outcomes.handle(op,b);
            case 32,33,34,35,36,37,39,40,41,42,43,44 -> experiments.handle(op,b);
            default -> throw new ApiError(404,"RESOURCE_NOT_FOUND","没有此质量操作。");
        };
    }
    ObjectNode route(Connection c,ObjectNode session,ObjectNode req)throws Exception{
        return QualityRouting.route(c,session,req);
    }
    void exposed(Connection c,ObjectNode request)throws Exception{
        QualityRouting.exposed(c,request);
    }
    boolean stopped(Connection c,String runId)throws Exception{
        return QualityRouting.stopped(c,runId);
    }

    void tick()throws Exception{
        inspection.collect();
        outcomes.scan();
    }

    // 停用深检不影响到期补查、规则巡检与紧急停流。
    void query(){outcomes.query();}
    void deep(){inspection.deep();}

    static String text(JsonNode n,String key){return n.path(key).asText("").strip();}
    static String required(JsonNode n,String key){
        var v=text(n,key);
        if(v.isEmpty()||v.length()>512)throw ApiError.invalid("请提供有效的 "+key+"。").at(key);
        return v;
    }
    static String decisionReason(JsonNode body){
        String reason=text(body,"reason");
        if(!body.path("reason").isTextual()||reason.length()>2000||
                reason.codePoints().allMatch(cp->Character.isWhitespace(cp)||Character.isSpaceChar(cp)||cp==0xfeff))
            throw ApiError.invalid("请填写不超过 2000 字的处理说明。").at("reason");
        return reason;
    }
    static String agent(Connection c,JsonNode b)throws SQLException{
        var a=Checks.uuid(required(b,"agentId"));
        if(Db.one(c,"SELECT id FROM agents WHERE id=?",a)==null)
            throw new ApiError(404,"AGENT_NOT_FOUND","找不到 Agent。");
        return a;
    }
    static ObjectNode owned(Connection c,String table,String key,String a)throws SQLException{
        ObjectNode value=require(c,table,key);
        if(!a.isBlank()&&!a.equals(text(value,"agentId")))throw new ApiError(404,"RESOURCE_NOT_FOUND","该资源不属于所选 Agent。");
        return value;
    }
    static ObjectNode doc(ObjectNode row){
        return row==null?null:(ObjectNode)J.parse(row.path("doc").asText());
    }
    static ApiError conflict(String message){return new ApiError(409,"REVISION_CONFLICT",message);}
    static long millis(JsonNode val,long fallback){
        if(val==null||val.isNull()||val.isMissingNode()||val.asText("").isBlank())return fallback;
        try{return val.isIntegralNumber()?val.longValue():Instant.parse(val.asText()).toEpochMilli();}
        catch(Exception e){throw ApiError.invalid("时间须为 UTC 时间。");}
    }
    static boolean matches(JsonNode row,JsonNode b,String... fields){
        for(String k:fields)if(!text(b,k).isEmpty()&&!text(row,k).equals(text(b,k)))return false;
        long time=millis(row.get("createdAt"),0);
        return time>=millis(b.get("from"),Long.MIN_VALUE)&&time<millis(b.get("to"),Long.MAX_VALUE);
    }
    static JsonNode at(JsonNode row,String field){
        if(field.isBlank()||field.equals("$"))return row;
        if(field.startsWith("/"))return row.at(field);
        for(String key:field.replaceFirst("^\\$\\.","").split("\\.")){
            if(row.isArray()&&key.matches("[0-9]{1,8}"))row=row.path(Integer.parseInt(key));
            else row=row.path(key);
        }
        return row;
    }
    static void range(JsonNode n,String field,long min,long max){
        if(n.has(field)&&(!n.path(field).isIntegralNumber()||!n.path(field).canConvertToLong()
                ||n.path(field).longValue()<min||n.path(field).longValue()>max))
            throw ApiError.invalid("字段 "+field+" 超出允许范围。").at(field);
    }
    static ObjectNode base(String a,String parent,String status,String key){
        String uid=id();
        return J.obj("id",uid,key,uid,"agentId",a,"parentId",parent,"status",status);
    }
    static ObjectNode failure(Exception e){
        return e instanceof ApiError err?err.data():J.obj("code","QUALITY_JOB_FAILED","message","任务执行失败，请核实证据和配置。");
    }
    static boolean contains(JsonNode values,String expected){
        for(JsonNode v:values)if(expected.equals(v.asText()))return true;
        return false;
    }
    static void addUnique(ArrayNode values,String v){
        if(!v.isBlank()&&!contains(values,v))values.add(v);
    }
    static ObjectNode clean(JsonNode source){
        return (ObjectNode)redact(source);
    }
    static JsonNode redact(JsonNode source){
        if(source.isObject()){
            ObjectNode copy=J.obj();
            source.fields().forEachRemaining(f->{
                String k=f.getKey();
                if(!HttpAssetsDefinition.sensitive(k)&&!Set.of("userId","signature","credential","credentials","headers","apiKey").contains(k))
                    copy.set(k,redact(f.getValue()));
            });
            return copy;
        }
        if(source.isArray()){
            ArrayNode copy=J.arr();source.forEach(item->copy.add(redact(item)));return copy;
        }
        return source;
    }
}

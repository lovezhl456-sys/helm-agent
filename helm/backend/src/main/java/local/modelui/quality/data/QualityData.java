package local.modelui.quality.data;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.time.Instant;
import java.util.Set;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.core.SensitiveFields;
import local.modelui.persistence.Db;

import static local.modelui.quality.data.QualityStore.id;
import static local.modelui.quality.data.QualityStore.require;

/** 请求、评测和分流共用的字段校验及结果结构。 */
public final class QualityData {
    private QualityData() {}

    public static String text(JsonNode n,String key){return n.path(key).asText("").strip();}
    public static String required(JsonNode n,String key){
        var v=text(n,key);
        if(v.isEmpty()||v.length()>512)throw ApiError.invalid("请提供有效的 "+key+"。").at(key);
        return v;
    }
    public static String decisionReason(JsonNode body){
        String reason=text(body,"reason");
        if(!body.path("reason").isTextual()||reason.length()>2000||
                reason.codePoints().allMatch(cp->Character.isWhitespace(cp)||Character.isSpaceChar(cp)||cp==0xfeff))
            throw ApiError.invalid("请填写不超过 2000 字的处理说明。").at("reason");
        return reason;
    }
    public static String agent(Connection c,JsonNode b)throws SQLException{
        var a=Checks.uuid(required(b,"agentId"));
        if(Db.one(c,"SELECT id FROM agents WHERE id=?",a)==null)
            throw new ApiError(404,"AGENT_NOT_FOUND","找不到 Agent。");
        return a;
    }
    public static ObjectNode owned(Connection c,String table,String key,String a)throws SQLException{
        ObjectNode value=require(c,table,key);
        if(!a.isBlank()&&!a.equals(text(value,"agentId")))throw new ApiError(404,"RESOURCE_NOT_FOUND","该资源不属于所选 Agent。");
        return value;
    }
    public static ObjectNode doc(ObjectNode row){
        return row==null?null:(ObjectNode)J.parse(row.path("doc").asText());
    }
    public static ApiError conflict(String message){return new ApiError(409,"REVISION_CONFLICT",message);}
    public static long millis(JsonNode val,long fallback){
        if(val==null||val.isNull()||val.isMissingNode()||val.asText("").isBlank())return fallback;
        try{return val.isIntegralNumber()?val.longValue():Instant.parse(val.asText()).toEpochMilli();}
        catch(Exception e){throw ApiError.invalid("时间须为 UTC 时间。");}
    }
    public static boolean matches(JsonNode row,JsonNode b,String... fields){
        for(String k:fields)if(!text(b,k).isEmpty()&&!text(row,k).equals(text(b,k)))return false;
        long time=millis(row.get("createdAt"),0);
        return time>=millis(b.get("from"),Long.MIN_VALUE)&&time<millis(b.get("to"),Long.MAX_VALUE);
    }
    public static JsonNode at(JsonNode row,String field){
        if(field.isBlank()||field.equals("$"))return row;
        if(field.startsWith("/"))return row.at(field);
        for(String key:field.replaceFirst("^\\$\\.","").split("\\.")){
            if(row.isArray()&&key.matches("[0-9]{1,8}"))row=row.path(Integer.parseInt(key));
            else row=row.path(key);
        }
        return row;
    }
    public static void range(JsonNode n,String field,long min,long max){
        if(n.has(field)&&(!n.path(field).isIntegralNumber()||!n.path(field).canConvertToLong()
                ||n.path(field).longValue()<min||n.path(field).longValue()>max))
            throw ApiError.invalid("字段 "+field+" 超出允许范围。").at(field);
    }
    public static ObjectNode base(String a,String parent,String status,String key){
        String uid=id();
        return J.obj("id",uid,key,uid,"agentId",a,"parentId",parent,"status",status);
    }
    public static ObjectNode failure(Exception e){
        return e instanceof ApiError err?err.data():J.obj("code","QUALITY_JOB_FAILED","message","任务执行失败，请核实证据和配置。");
    }
    public static boolean contains(JsonNode values,String expected){
        for(JsonNode v:values)if(expected.equals(v.asText()))return true;
        return false;
    }
    public static void addUnique(ArrayNode values,String v){
        if(!v.isBlank()&&!contains(values,v))values.add(v);
    }
    public static ObjectNode clean(JsonNode source){
        return (ObjectNode)redact(source);
    }
    public static JsonNode redact(JsonNode source){
        if(source.isObject()){
            ObjectNode copy=J.obj();
            source.fields().forEachRemaining(f->{
                String k=f.getKey();
                if(!SensitiveFields.matches(k)&&!Set.of("userId","signature","credential","credentials","headers","apiKey").contains(k))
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

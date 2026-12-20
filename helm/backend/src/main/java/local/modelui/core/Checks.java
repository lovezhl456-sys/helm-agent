package local.modelui.core;

import com.fasterxml.jackson.databind.JsonNode;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Base64;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

public final class Checks {
    public static void fields(JsonNode n,String... names){
        if(n==null||!n.isObject()||n.size()!=names.length||Arrays.stream(names).anyMatch(k->!n.has(k)))
            throw ApiError.invalid("请求字段不完整或包含不支持的字段。");
    }
    public static String uuid(String s){
        try {String id=UUID.fromString(s).toString();if(id.equalsIgnoreCase(s))return id;} catch(RuntimeException ignored){}
        throw ApiError.invalid("需要 UUID 格式的编号。");
    }
    public static String id(JsonNode row,String key){return row.path(key).asText(null);}
    public static String name(JsonNode n){
        String s=n.isTextual()?n.textValue().strip():"";
        if(s.isEmpty()||s.codePointCount(0,s.length())>120)throw ApiError.invalid("工作流名称须为 1 至 120 个字符。");
        return s;
    }
    public static long positive(JsonNode n){
        if(!n.isIntegralNumber()||!n.canConvertToLong()||n.longValue()<1)throw ApiError.invalid("需要有效的修订号。");
        return n.longValue();
    }
    public static String keyword(String s){
        String k=s==null?"":s.strip();if(k.codePointCount(0,k.length())>256)throw ApiError.invalid("关键词最多 256 个字符。");return k;
    }
    public static Long number(String s){
        if(s==null)return null;try{return Long.parseLong(s);}catch(NumberFormatException e){throw ApiError.invalid("查询参数无效。");}
    }
    public static int limit(String s,int fallback,int max){
        long n=s==null?fallback:number(s);if(n<1||n>max)throw ApiError.invalid("每页数量超出允许范围。");return (int)n;
    }
    public static void known(Map<String,String> q,String... names){
        if(!Set.of(names).containsAll(q.keySet()))throw ApiError.invalid("查询参数无效。");
    }
    public static String optionalId(Map<String,String> q,String key){return q.containsKey(key)?uuid(q.get(key)):null;}
    public static String cursor(Object... values){
        return Base64.getUrlEncoder().withoutPadding().encodeToString(J.json(J.arr(values)).getBytes(StandardCharsets.UTF_8));
    }
    public static JsonNode position(String mark,int size){
        if(mark==null)return null;
        try{
            if(mark.indexOf('=')>=0)throw new IllegalArgumentException();
            JsonNode a=J.parse(new String(Base64.getUrlDecoder().decode(mark),StandardCharsets.UTF_8));
            if(!a.isArray()||a.size()!=size||!a.get(0).isIntegralNumber()||!a.get(0).canConvertToLong())throw new IllegalArgumentException();
            uuid(a.get(1).asText());
            if(size==3&&(!a.get(2).isIntegralNumber()||!a.get(2).canConvertToLong()))throw new IllegalArgumentException();
            return a;
        }catch(RuntimeException e){throw new ApiError(400,"CURSOR_INVALID","分页游标无效。");}
    }
    public static String stamp(JsonNode row,String key){return row.hasNonNull(key)?Timestamps.stamp(row.path(key).asLong()):null;}
    public static JsonNode decoded(JsonNode row,String key){return J.parse(id(row,key));}
}

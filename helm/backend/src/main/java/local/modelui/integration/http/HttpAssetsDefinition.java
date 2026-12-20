package local.modelui.integration.http;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.net.URI;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Pattern;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.core.SensitiveFields;
import local.modelui.core.WorkflowDefaults;

public final class HttpAssetsDefinition {
    static final Pattern SLOT=Pattern.compile("\\{([A-Za-z_][A-Za-z_0-9]*)}");
    private static final Set<String> METHODS=Set.of("GET","HEAD","POST","PUT","PATCH","DELETE");
    private static final Set<String> TYPES=Set.of("string","number","integer","boolean","array","object");
    private static final Set<String> RESERVED=Set.of("apiResult","apiCall","text","question","vars","nodes","__proto__","prototype","constructor");
    // 这些名称可用作普通 HTTP 入参，但不能成为工作流上下文的同名出参。
    private static final Set<String> CONTEXT=Set.of("session","system","message","approved","conversation",
            "routeDecision","degradation","workflowResult","flowTerminal","endValue","terminal",
            "_scopeWrites","_generalRecovery",WorkflowDefaults.APPROVED_ACTIONS);
    private static final Set<String> RESTRICTED=Set.of("host","cookie","set-cookie","content-length","connection","upgrade","expect","transfer-encoding","content-type","origin","referer","forwarded","accept-encoding","te","trailer","via");
    private HttpAssetsDefinition(){}
    static boolean reservedOutput(String name) {
        return RESERVED.contains(name) || CONTEXT.contains(name);
    }

    /** 新接口只暴露 apiResult。旧接口保留非冲突别名，已存在的作用域永远不由映射结果替换。 */
    public static void applyResult(ObjectNode output, ObjectNode mapped, ObjectNode call, String outputScope) {
        if (!"apiResult".equals(outputScope))
            mapped.properties().forEach(field -> {
                if (!reservedOutput(field.getKey())) output.set(field.getKey(), field.getValue().deepCopy());
            });
        output.set("apiResult", mapped);
        output.set("apiCall", call);
        output.put("text", J.json(mapped));
    }
    public static boolean sensitive(String name) {
        return SensitiveFields.matches(name);
    }
    static String string(JsonNode obj,String key,int max) {
        JsonNode value=obj.path(key);
        if(!value.isTextual()||value.asText().isBlank()||value.asText().length()>max||value.asText().chars().anyMatch(c->c<32||c==127))
            throw ApiError.invalid("请检查字段 "+key+"。");
        return value.asText().strip();
    }
    private static String header(String key){
        String k=key.toLowerCase(Locale.ROOT);
        if(!key.matches("[a-zA-Z][a-zA-Z0-9_-]{0,95}")||RESTRICTED.contains(k)||k.startsWith("proxy-")||k.startsWith("sec-")||k.startsWith("x-forwarded-"))
            throw ApiError.invalid("请求头名称不可用。");
        return key;
    }
    public static URI uri(String url){
        URI u;
        try{u=URI.create(SLOT.matcher(url).replaceAll("value"));}
        catch(RuntimeException invalid){throw ApiError.invalid("接口地址无效。");}
        String authority=u.getRawAuthority(),scheme=u.getScheme();
        if(scheme==null||!(scheme.equalsIgnoreCase("http")||scheme.equalsIgnoreCase("https"))||u.getHost()==null||u.getRawUserInfo()!=null||u.getQuery()!=null||u.getFragment()!=null||u.getPort()>65535||u.getPort()==0)
            throw ApiError.invalid("使用 HTTP(S) 地址，查询参数请在入参中定义。");
        if(!url.regionMatches(true,0,scheme+"://"+authority,0,scheme.length()+3+authority.length()))
            throw ApiError.invalid("路径变量只能出现在地址路径中。");
        return u;
    }
    public static String origin(String url){
        URI u=uri(url);String scheme=u.getScheme().toLowerCase(Locale.ROOT);
        return scheme+"://"+u.getHost().toLowerCase(Locale.ROOT)+":"+(u.getPort()<0?(scheme.equals("https")?443:80):u.getPort());
    }
    public static ObjectNode normalize(JsonNode raw){
        String name=string(raw,"name",120),url=string(raw,"url",2000),method=string(raw,"method",8).toUpperCase(Locale.ROOT);
        if(!METHODS.contains(method))throw ApiError.invalid("HTTP 方法不受支持。");
        uri(url);
        JsonNode timeout=raw.path("timeoutMs");
        if(!timeout.isMissingNode()&&(!timeout.isIntegralNumber()||!timeout.canConvertToInt()))throw ApiError.invalid("超时应为整数毫秒。");
        int ms=timeout.asInt(8000);
        if(ms<100||ms>30000)throw ApiError.invalid("接口超时须在 100 至 30000 毫秒之间。");
        JsonNode auth=raw.path("auth");String mode=auth.path("mode").asText("none");
        if(!Set.of("none","bearer","apiKey").contains(mode))throw ApiError.invalid("鉴权方式无效。");
        String authHeader=mode.equals("apiKey")?header(string(auth,"header",96)):"Authorization";
        ObjectNode authDef=J.obj("mode",mode);
        if(mode.equals("apiKey"))authDef.put("header",authHeader);
        ArrayNode ins=J.arr(),outs=J.arr();Set<String> slots=new HashSet<>();
        SLOT.matcher(url).results().forEach(m->slots.add(m.group(1)));
        for(boolean output:List.of(false,true)){
            String list=output?"outputs":"inputs";JsonNode fields=raw.path(list);
            if(!fields.isArray()||fields.size()>64)throw ApiError.invalid("入参和出参各支持 0 至 64 个字段。");
            Set<String> names=new HashSet<>(),destinations=new HashSet<>();
            for(JsonNode f:fields){
                String n=string(f,"name",64),type=string(f,"type",12);
                if(output&&reservedOutput(n))
                    throw ApiError.invalid("出参「"+n+"」与工作流保留字段重名，请修改字段名并保留原响应路径。")
                            .at("outputs["+outs.size()+"].name");
                if(!n.matches("[a-zA-Z_][a-zA-Z_0-9]*")||RESERVED.contains(n)||!names.add(n)||!TYPES.contains(type))
                    throw ApiError.invalid("字段名或类型无效，字段名要唯一。");
                if(f.has("required")&&!f.get("required").isBoolean())throw ApiError.invalid("必填标记无效。");
                boolean required=f.path("required").asBoolean(true);
                var field=J.obj("name",n,"type",type,"required",required);
                if(output){
                    String path=string(f,"path",256);
                    if(!path.equals("$")&&!path.matches("[a-zA-Z_0-9-]+(?:\\.[a-zA-Z_0-9-]+)*")&&!path.startsWith("/"))
                        throw ApiError.invalid("响应路径使用点号、数组索引或 JSON Pointer，根路径用 $。");
                    if(path.startsWith("/")&&Pattern.compile("~(?![01])").matcher(path).find())throw ApiError.invalid("JSON Pointer 转义无效。");
                    outs.add(field.put("path",path));
                    continue;
                }
                String loc=string(f,"in",8),target=string(f,"target",96);
                if(!Set.of("query","path","header","body").contains(loc))throw ApiError.invalid("输入参数位置无效。");
                if(!destinations.add(loc+":"+(loc.equals("header")?target.toLowerCase(Locale.ROOT):target)))throw ApiError.invalid("同一请求位置存在重复参数。");
                if(loc.equals("header"))header(target);
                if(sensitive(target)||sensitive(n)||(loc.equals("header")&&!mode.equals("none")&&target.equalsIgnoreCase(authHeader)))
                    throw ApiError.invalid("凭据请在鉴权设置中填写。");
                if(loc.equals("path")&&(!slots.remove(target)||!required))
                    throw ApiError.invalid("路径参数须必填，并对应地址中的 {参数名}。");
                if(loc.equals("body")&&(method.equals("GET")||method.equals("HEAD")))throw ApiError.invalid("此方法不支持请求体参数。");
                if(!loc.equals("body")&&Set.of("array","object").contains(type))throw ApiError.invalid("对象和数组仅用于 JSON 请求体。");
                ins.add(field.put("in",loc).put("target",target));
            }
        }
        if(!slots.isEmpty())throw ApiError.invalid("请为地址中的路径变量定义必填入参。");
        return J.obj("name",name,"method",method,"url",url,"timeoutMs",ms,"auth",authDef,"inputs",ins,"outputs",outs);
    }
    public static boolean matches(JsonNode val,String type) {
        return switch(type){
            case "string" -> val.isTextual();
            case "integer" -> val.isIntegralNumber() || (val.isNumber() && val.decimalValue().stripTrailingZeros().scale() <= 0);
            case "number" -> val.isNumber();
            case "boolean" -> val.isBoolean();
            case "array" -> val.isArray();
            case "object" -> val.isObject();
            default -> false;
        };
    }
}

package local.modelui.quality;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import jakarta.servlet.http.HttpServletRequest;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.HexFormat;
import java.util.Set;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.core.MountedConfig;
import local.modelui.quality.data.QualityPopulation;

/** 同源操作与外部来源有独立的身份边界。签名原文与验收适配器一致。 */
public final class QualityAccess {
    private static final Set<Integer> PRIVATE=Set.of(2,6,15,37);
    private static ApiError denied(){return new ApiError(403,"SOURCE_DENIED","接入来源或授权范围无效。");}

    private static JsonNode sources(){
        String file=System.getenv("MODEL_UI_QUALITY_SOURCES_FILE");
        if(file==null||file.isBlank())return J.parse(System.getenv().getOrDefault("MODEL_UI_QUALITY_SOURCES","{}"));
        try{return MountedConfig.mountedJson(file);}
        catch(Exception unavailable){throw denied();}
    }
    // 运维页只显示能接收新回合的来源数量。配置不可读与尚未接入分别表示。
    public static Integer inputSourceCount(){
        try{
            JsonNode all=sources();
            if(!all.isObject())return null;
            int count=0;
            for(var source:all.properties()){
                var cfg=source.getValue();
                if(source.getKey().matches("[A-Za-z0-9_-]{1,80}")&&cfg.path("key").asText("").length()>=16
                    &&has(cfg.path("operations"),"2")&&cfg.path("agents").isArray()&&!cfg.path("agents").isEmpty())count++;
            }
            return count;
        }catch(ApiError malformed){return null;}
    }
    static String source(HttpServletRequest req,int op,ObjectNode b,String key,byte[] bytes){
        if(!PRIVATE.contains(op))return "desktop";
        String name=req.getHeader("X-Quality-Source"),stamp=req.getHeader("X-Quality-Timestamp");
        String sign=req.getHeader("X-Quality-Signature");
        if(name==null||stamp==null||sign==null||!name.matches("[A-Za-z0-9_-]{1,80}"))throw denied();
        try{
            long at=Long.parseLong(stamp),now=Instant.now().getEpochSecond();
            if(at<now-300||at>now+300)throw denied();
            JsonNode config=sources().path(name);
            String secret=config.path("key").asText("");
            if(secret.length()<16||!has(config.path("operations"),String.valueOf(op)))throw denied();
            String digest=HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
            String message=String.join("\n",req.getMethod(),req.getRequestURI(),name,stamp,key,digest);
            Mac mac=Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8),"HmacSHA256"));
            if(!MessageDigest.isEqual(mac.doFinal(message.getBytes(StandardCharsets.UTF_8)),HexFormat.of().parseHex(sign)))throw denied();
            if(op!=37)allow(config,b.path("agentId").asText());
            // 只信服务端环境和已验签来源的配置。历史无标记的数据不能推断成自然流量。
            if(op==2)req.setAttribute("helm.trafficPurpose",QualityPopulation.purpose(config));
            return name;
        }catch(Exception e){throw denied();}
    }
    static void verifyAgent(String source,String agent){
        allow(sources().path(source),agent);
    }
    private static void allow(JsonNode config,String agent){
        if(!has(config.path("agents"),"*")&&!has(config.path("agents"),agent))throw denied();
    }
    private static boolean has(JsonNode list,String value){
        for(JsonNode v:list)if(v.asText().equals(value))return true;
        return false;
    }
}

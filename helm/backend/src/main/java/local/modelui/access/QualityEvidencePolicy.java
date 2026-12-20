package local.modelui.access;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.NullNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Pattern;
import local.modelui.core.J;

/** 原始调用证据只在后端私有数据目录内使用。任何展示入口和检索都使用相同投影。 */
public final class QualityEvidencePolicy {
    private static final Set<String> SECRETS=Set.of("authorization","proxyauthorization","cookie","setcookie","apikey","secret","password","passwd","accesstoken","token","bearer","refreshtoken","credential","credentials","signature","privatekey","userid","xqualitysignature","xapikey","authkey","reasoningcontent","modelprofilejson","clientsecret","accesskey","authtoken","unitid","subjectid");
    private static final Pattern KEY_VALUE=Pattern.compile("(?i)([\"']?(?:authorization|api[_-]?key|client[_-]?secret|password|token|secret|cookie|user[_-]?id)[\"']?\\s*[:=]\\s*[\"']?)(?:Bearer\\s+)?[^,\\s\"'\\]\\};&]+");
    private static final Pattern BEARER=Pattern.compile("(?i)\\bBearer\\s+[^\\s\"',}]+|\\bsk-[a-zA-Z0-9_-]{12,}");
    // 仅跳过不含任一必要前缀的字段。真实替换始终由上方规则完成，保留大小写、边界与 Unicode 语义。
    private static boolean mayContainSecret(String raw){
        if(raw.indexOf('=')>=0||raw.indexOf(':')>=0)return true;
        for(int i=2;i<raw.length();i++){
            char c=raw.charAt(i);
            if(c=='-'&&raw.regionMatches(true,i-2,"sk",0,2))return true;
            if(c<=32&&i>=6&&raw.regionMatches(true,i-6,"Bearer",0,6))return true;
        }
        return false;
    }
    public static String clean(String raw){
        if(raw==null||!mayContainSecret(raw))return raw;
        return BEARER.matcher(KEY_VALUE.matcher(raw).replaceAll("$1[隐藏]")).replaceAll("[隐藏]");
    }
    public static JsonNode view(JsonNode n){
        if(n==null||n.isNull())return NullNode.instance;
        if(n.isTextual()){
            String raw=n.textValue(),safe=clean(raw);
            return safe==raw?n:J.tree(safe);
        }
        if(n.isObject()){
            ObjectNode out=J.obj();
            n.fields().forEachRemaining(f->{
                String key=f.getKey();
                if(key.equals("_responseItems")||key.equals("encrypted_content"))return;
                String normalized=key.toLowerCase(Locale.ROOT).replace("-","").replace("_","");
                if(SECRETS.contains(normalized)||normalized.endsWith("password")||normalized.endsWith("apikey")||normalized.endsWith("secret"))
                    out.put(key,"[隐藏]");
                else if(!key.equals("profile")&&!key.equals("_key")&&!key.equals("_source")&&!key.equals("_actor"))
                    out.set(key,view(f.getValue()));
            });
            return out;
        }
        if(n.isArray()){ArrayNode out=J.arr();n.forEach(v->out.add(view(v)));return out;}
        return n;
    }
    public static ObjectNode safe(JsonNode n){return (ObjectNode)view(n);}
}

package local.modelui.integration.model;

import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectReader;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CancellationException;
import java.util.function.BooleanSupplier;
import local.modelui.core.ApiError;
import local.modelui.core.J;

public final class McpSession implements AutoCloseable {
    private static final int MAX=1024*1024;
    private static final ObjectReader UNIQUE=J.reader()
            .with(DeserializationFeature.FAIL_ON_READING_DUP_TREE_KEY);
    private final McpRegistry.Server server;
    private final ProvidersHttp http;
    private final BooleanSupplier cancelled;
    private String sessionId,version;
    private int seq;
    private McpSession(McpRegistry.Server server,ProvidersHttp http,BooleanSupplier cancelled) {
        this.server=server;this.http=http;this.cancelled=cancelled;
    }
    private static ApiError bad(){return new ApiError(422,"MCP_PROTOCOL","MCP 服务返回了无效的协议响应。");}
    private static ApiError limit(){return new ApiError(422,"MCP_LIMIT","MCP 响应超过 1 MiB。");}

    public static McpSession open(McpRegistry.Server server,ProvidersHttp http,BooleanSupplier cancelled) {
        McpSession session=new McpSession(server,http,cancelled);
        try {
            JsonNode init=session.send("initialize",J.obj("protocolVersion","2025-11-25","capabilities",J.obj(),"clientInfo",J.obj("name","Model UI","version","1")),true);
            String v=init.path("protocolVersion").asText("");
            if (!List.of("2025-11-25","2025-06-18","2025-03-26").contains(v) || !init.path("capabilities").path("tools").isObject())
                throw new ApiError(422,"MCP_CAPABILITY","服务没有协商到支持的 MCP 工具协议。");
            session.version=v;
            session.send("notifications/initialized",null,false);return session;
        } catch(RuntimeException e){session.close();throw e;}
    }
    private Map<String,String> headers() {
        Map<String,String> h=new LinkedHashMap<>();
        h.put("Accept","application/json, text/event-stream");
        if(!server.bearer.isEmpty())h.put("Authorization","Bearer "+server.bearer);
        if(sessionId!=null)h.put("Mcp-Session-Id",sessionId);
        if(version!=null)h.put("MCP-Protocol-Version",version);return h;
    }
    @Override public void close() {
        if(sessionId==null)return;
        try{http.request("DELETE",server.endpoint,null,headers(),null,Duration.ofSeconds(2),ProvidersHttp.ALWAYS,(status,h,in)->null);}
        catch(IOException | RuntimeException ignored){/* 关闭尝试不覆盖原调用的结果。 */}
        finally{sessionId=null;}
    }
    public JsonNode send(String method,JsonNode params,boolean reply) {
        return send(method,params,reply,false);
    }
    // 业务键和查证状态不能以后一个同名字段覆盖前一个值。
    public JsonNode send(String method,JsonNode params,boolean reply,boolean uniqueFields) {
        int id=++seq;
        ObjectNode body=J.obj("jsonrpc","2.0","method",method);
        if(reply)body.put("id",id);if(params!=null)body.set("params",params);
        Map<String,String> h=headers();h.put("Content-Type","application/json");
        try {
            return http.request("POST",server.endpoint,null,h,J.json(body).getBytes(StandardCharsets.UTF_8),Duration.ofSeconds(25),cancelled,(status,headers,in)->{
                if(status<200 || status>299)throw new ApiError(422,"MCP_HTTP","MCP 服务返回 HTTP "+status+"。").upstream(status);
                if(method.equals("initialize")) {
                    String value=ProvidersHttp.header(headers,"Mcp-Session-Id");
                    if(value!=null && (value.isBlank() || value.chars().anyMatch(c->c<33 || c>126)))throw bad();
                    sessionId=value;
                }
                if(!reply)return com.fasterxml.jackson.databind.node.NullNode.getInstance();
                String ct=ProvidersHttp.header(headers,"content-type");
                if(ct!=null && ct.toLowerCase(Locale.ROOT).startsWith("text/event-stream"))return parseSse(in,id,uniqueFields);
                byte[] bytes=in.readNBytes(MAX+1);if(bytes.length>MAX)throw limit();
                return result(json(bytes,uniqueFields),id);
            });
        } catch(ApiError | CancellationException e){throw e;}
        catch(IOException | IllegalArgumentException e){throw new ApiError(422,"MCP_TRANSPORT","未能确认 MCP 响应，请检查地址、凭据和服务状态。");}
    }
    private static JsonNode json(byte[] bytes,boolean uniqueFields) {
        try{JsonNode n=uniqueFields?UNIQUE.readValue(bytes):J.readTree(bytes);if(n==null || !n.isObject())throw bad();return n;}
        catch(IOException invalid){throw bad();}
    }
    private static boolean matches(JsonNode message,int id) {
        // 超长整数直接转 long 会截掉高位，可能把另一笔响应错当成本次回执。
        var field=message.path("id");
        return field.isIntegralNumber() && field.canConvertToInt() && field.intValue()==id && !message.has("method");
    }
    private static JsonNode result(JsonNode message,int id) {
        if(!"2.0".equals(message.path("jsonrpc").textValue()) || !matches(message,id))throw bad();
        if(message.has("error")) {
            JsonNode code=message.path("error").path("code");
            throw new ApiError(422,"MCP_RPC_ERROR","MCP 服务返回错误，代码 "+(code.isIntegralNumber()?code.toString():"未知")+"。");
        }
        if(!message.has("result"))throw bad();return message.get("result");
    }
    private static JsonNode parseSse(InputStream in,int id,boolean uniqueFields)throws IOException {
        BufferedInputStream input=new BufferedInputStream(in);
        ByteArrayOutputStream line=new ByteArrayOutputStream(),data=new ByteArrayOutputStream();int count=0;
        for(int b;(b=input.read())!=-1;) {
            if(++count>MAX)throw limit();
            if(b!='\n'){line.write(b);continue;}
            byte[] value=line.toByteArray();line.reset();
            int len=value.length;if(len>0 && value[len-1]=='\r')len--;
            if(len==0){
                if(data.size()==0)continue;
                byte[] bytes=data.toByteArray();data.reset();
                boolean blank=true;for(byte c:bytes)if(c!=' ' && c!='\t' && c!='\n' && c!='\r'){blank=false;break;}
                if(blank)continue;
                JsonNode message=json(bytes,uniqueFields);
                if(matches(message,id))return result(message,id);
            }else if(len>=5 && value[0]=='d' && value[1]=='a' && value[2]=='t' && value[3]=='a' && value[4]==':'){
                int offset=len>5 && value[5]==' '?6:5;data.write(value,offset,len-offset);data.write('\n');
            }
        }
        throw bad();
    }
    ArrayNode tools() {
        ObjectNode params=J.obj();Set<String> seen=new HashSet<>();ArrayNode tools=J.arr();
        while(true){
            JsonNode reply=send("tools/list",params,true);
            if(!reply.path("tools").isArray())throw bad();
            for(JsonNode tool:reply.path("tools"))tools.add(tool);
            if(tools.size()>128)throw ApiError.invalid("服务工具数量超过 128。");
            String cursor=reply.path("nextCursor").textValue();
            if(cursor==null)return McpRegistry.definitions(tools);
            if(!seen.add(cursor) || seen.size()>128)throw bad();params=J.obj("cursor",cursor);
        }
    }
}

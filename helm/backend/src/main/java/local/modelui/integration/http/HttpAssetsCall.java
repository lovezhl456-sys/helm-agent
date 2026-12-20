package local.modelui.integration.http;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.net.ConnectException;
import java.net.ProxySelector;
import java.net.URI;
import java.net.URLEncoder;
import java.net.UnknownHostException;
import java.net.http.HttpClient;
import java.net.http.HttpConnectTimeoutException;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.net.http.HttpTimeoutException;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Flow.Subscription;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.integration.model.ProvidersHttp;
import local.modelui.integration.model.RuntimePolicy;

/** 管理页调试与工作流运行使用同一路径。响应流限量，记录保留脱敏后的实际往返。 */
public final class HttpAssetsCall {
    private static final int MAX_BYTES=48*1024;
    // 仅依据实际历史回执识别本站内置数据，不能按订单号、节点名字或今天的接口定义猜测。
    public static boolean exampleOrder(JsonNode call){
        if(!"GET".equals(call.path("method").asText())||!call.path("ok").asBoolean())return false;
        try{
            URI source=URI.create(call.path("request").path("url").asText());
            return source.getHost()!=null&&Set.of("localhost","127.0.0.1","[::1]").contains(source.getHost())
                &&"/practice/model-ui/examples/orders/A1024.json".equals(source.getPath());
        }catch(IllegalArgumentException ignored){return false;}
    }
    private HttpClient cached;
    private synchronized HttpClient client(){
        if(cached!=null)return cached;
        var builder=HttpClient.newBuilder().version(HttpClient.Version.HTTP_1_1)
            .connectTimeout(Duration.ofSeconds(8)).followRedirects(HttpClient.Redirect.NEVER)
            .proxy(ProxySelector.of(null));
        String ca=System.getenv("SSL_CERT_FILE");
        if(ca!=null&&!ca.isBlank())try{
            builder.sslContext(ProvidersHttp.sslWithCa(java.nio.file.Path.of(ca)));
        }catch(Exception e){throw new ApiError(503,"API_CA_INVALID","接口信任证书不可用，未发送请求。");}
        return cached=builder.build();
    }

    private static ObjectNode failed(ObjectNode call,String code,String msg,String delivery){
        call.put("ok",false).put("delivery",delivery).set("error",J.obj("code",code,"message",msg));
        return call;
    }
    private static String escaped(String s){return URLEncoder.encode(s,StandardCharsets.UTF_8).replace("+","%20");}
    private static String redact(String s,String secret){return secret==null?s:s.replace(secret,"[已隐藏]");}
    private static JsonNode safe(JsonNode value,String secret){
        if(value.isObject()){
            ObjectNode obj=J.obj();value.fields().forEachRemaining(e->obj.set(redact(e.getKey(),secret),
                    HttpAssetsDefinition.sensitive(e.getKey())?J.tree("[已隐藏]"):safe(e.getValue(),secret)));
            return obj;
        }
        if(value.isArray()){ArrayNode arr=J.arr();value.forEach(v->arr.add(safe(v,secret)));return arr;}
        if(value.isTextual())return J.tree(redact(value.textValue(),secret));
        return value;
    }

    public ObjectNode run(ObjectNode def,String secret,JsonNode values){
        long start=System.nanoTime();
        String method=def.path("method").asText(),url=def.path("url").asText();
        ObjectNode call=J.obj("apiId",def.get("id"),"name",def.get("name"),"revision",def.get("revision"),"method",method,"status",null,"elapsedMs",0);
        if(!values.isObject()||J.json(values).getBytes(StandardCharsets.UTF_8).length>MAX_BYTES)
            return failed(call,"API_INPUT_INVALID","接口参数须为 JSON 对象且不超过 48 KiB。","notSent");
        ObjectNode headers=J.obj(),body=J.obj();List<String> query=new ArrayList<>();Set<String> names=new HashSet<>();
        for(JsonNode f:def.path("inputs")){
            String n=f.path("name").asText(),dst=f.path("target").asText();names.add(n);
            JsonNode v=values.get(n);
            if(v==null||v.isNull()){
                if(f.path("required").asBoolean())return failed(call,"API_INPUT_MISSING","缺少必填入参 "+n+"。","notSent");
                continue;
            }
            if(!HttpAssetsDefinition.matches(v,f.path("type").asText()))return failed(call,"API_INPUT_TYPE","入参类型不匹配 "+n+"。","notSent");
            switch(f.path("in").asText()){
                case "body" -> body.set(dst,v);
                case "header" -> headers.put(dst,v.asText());
                case "path" -> {
                    if(v.asText().equals(".")||v.asText().equals("..")||v.asText().isEmpty())return failed(call,"API_INPUT_INVALID","路径参数无效 "+n+"。","notSent");
                    url=url.replace("{"+dst+"}",escaped(v.asText()));
                }
                case "query" -> query.add(escaped(dst)+"="+escaped(v.asText()));
            }
        }
        for(var keys=values.fieldNames();keys.hasNext();){String n=keys.next();if(!names.contains(n))return failed(call,"API_INPUT_INVALID","存在未定义的入参 "+n+"。","notSent");}
        if(!query.isEmpty())url+="?"+String.join("&",query);
        HttpRequest request;
        boolean hasBody=!body.isEmpty()||(!Set.of("GET","HEAD").contains(method)&&hasBodyDefinition(def));
        try{
            var builder=HttpRequest.newBuilder(URI.create(url)).timeout(Duration.ofMillis(def.path("timeoutMs").asLong()));
            builder.header("Accept","application/json");
            headers.fields().forEachRemaining(e->builder.header(e.getKey(),e.getValue().asText()));
            if(secret!=null){
                JsonNode auth=def.path("auth");
                String h=auth.path("header").asText("Authorization");
                builder.header(h,"bearer".equals(auth.path("mode").asText())?"Bearer "+secret:secret);
                headers.put(h,"[已隐藏]");
            }
            if(hasBody)builder.header("Content-Type","application/json");
            request=builder.method(method,hasBody?HttpRequest.BodyPublishers.ofString(J.json(body)):HttpRequest.BodyPublishers.noBody()).build();
        }catch(IllegalArgumentException ex){return failed(call,"API_REQUEST_INVALID","请求地址或请求头格式无效。","notSent");}
        ObjectNode sent=J.obj("url",redact(url,secret),"headers",safe(headers,secret),"parameters",safe(values,secret),"body",hasBody?safe(body,secret):null);
        call.set("request",sent);
        if(J.json(sent).getBytes(StandardCharsets.UTF_8).length>64*1024)return failed(call,"API_INPUT_INVALID","展开后的接口请求超过 64 KiB。","notSent");
        HttpClient client;
        try{
            RuntimePolicy.destination(request.uri());
            client=client();
        }catch(ApiError blocked){return failed(call,blocked.code,blocked.getMessage(),"notSent");}
        CompletableFuture<HttpResponse<byte[]>> future=client.sendAsync(request,info->new LimitedBody());
        try{
            HttpResponse<byte[]> res=future.get(def.path("timeoutMs").asLong(),TimeUnit.MILLISECONDS);
            int status=res.statusCode();call.put("status",status).put("delivery","received");
            String raw=new String(res.body(),StandardCharsets.UTF_8);
            JsonNode response=null;
            if(!raw.isBlank()){
                try{response=J.readTree(raw);}catch(IOException badJson){/* 文本响应仍可在调试回执中查看。 */}
            }
            call.set("response",response==null?J.tree(redact(raw,secret)):safe(response,secret));
            if(status<200||status>=300)return failed(call,"API_HTTP_STATUS","接口返回 HTTP "+status+"。","received");
            ObjectNode mapped=J.obj();
            for(JsonNode f:def.path("outputs")){
                String path=f.path("path").asText();
                JsonNode v=select(response,path);
                if(v==null||v.isMissingNode()||v.isNull()){
                    if(!f.path("required").asBoolean())continue;
                    return failed(call,"API_OUTPUT_MISSING","响应缺少必填字段 "+path+"。","received");
                }
                if(!HttpAssetsDefinition.matches(v,f.path("type").asText()))return failed(call,"API_OUTPUT_TYPE","响应字段类型不匹配 "+path+"。","received");
                JsonNode cleaned=select(call.get("response"),path);
                mapped.set(f.path("name").asText(),cleaned==null||cleaned.isMissingNode()?J.tree("[已隐藏]"):cleaned);
            }
            call.set("mapped",mapped);return call.put("ok",true);
        }catch(TimeoutException e){
            future.cancel(true);return failed(call,"API_TIMEOUT","等待接口超时，无法确认对端是否已完成。","unknown");
        }catch(InterruptedException e){
            future.cancel(true);Thread.currentThread().interrupt();return failed(call,"API_INTERRUPTED","等待中断，对端执行结果未知。","unknown");
        }catch(ExecutionException e){
            String delivery="unknown",code="API_TRANSPORT_ERROR",message="连接中断，无法确认对端结果。";
            for(Throwable why=e.getCause();why!=null;why=why.getCause()){
                if(why instanceof LimitException){code="API_RESPONSE_TOO_LARGE";message="接口响应超过 48 KiB。";delivery="received";break;}
                if(why instanceof HttpTimeoutException){code="API_TIMEOUT";message="接口请求超时。";if(why instanceof HttpConnectTimeoutException)delivery="notSent";break;}
                if(why instanceof ConnectException||why instanceof UnknownHostException||why instanceof javax.net.ssl.SSLHandshakeException){
                    code="API_CONNECT_FAILED";delivery="notSent";message="无法建立目标连接，请检查地址和服务。";break;
                }
            }
            return failed(call,code,message,delivery);
        }finally{call.put("elapsedMs",TimeUnit.NANOSECONDS.toMillis(System.nanoTime()-start));}
    }
    private static boolean hasBodyDefinition(JsonNode def){for(JsonNode f:def.path("inputs"))if(f.path("in").asText().equals("body"))return true;return false;}
    public static JsonNode select(JsonNode value,String path){
        if(value==null||path.equals("$"))return value;
        if(path.startsWith("/"))return value.at(path);
        for(String part:path.split("\\.")){
            if(value.isArray()){
                try{value=value.path(Integer.parseInt(part));}catch(NumberFormatException invalid){return null;}
            }else value=value.path(part);
        }
        return value;
    }
    private static final class LimitException extends IOException{}
    private static final class LimitedBody implements HttpResponse.BodySubscriber<byte[]> {
        private Subscription sub;
        private final ByteArrayOutputStream buf=new ByteArrayOutputStream();
        private final CompletableFuture<byte[]> result=new CompletableFuture<>();
        public CompletionStage<byte[]> getBody(){return result;}
        public void onSubscribe(Subscription value){sub=value;sub.request(1);}
        public void onNext(List<ByteBuffer> batch){
            for(ByteBuffer bytes:batch){
                if(bytes.remaining()>MAX_BYTES-buf.size()){sub.cancel();result.completeExceptionally(new LimitException());return;}
                byte[] part=new byte[bytes.remaining()];bytes.get(part);buf.writeBytes(part);
            }
            sub.request(1);
        }
        public void onError(Throwable error){result.completeExceptionally(error);}
        public void onComplete(){result.complete(buf.toByteArray());}
    }
}

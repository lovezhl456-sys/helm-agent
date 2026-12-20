package local.modelui.integration.model;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.EOFException;
import java.io.FilterInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Proxy;
import java.net.ProxySelector;
import java.net.SocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyStore;
import java.security.cert.Certificate;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import java.time.Duration;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.concurrent.CancellationException;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.function.BooleanSupplier;
import javax.net.ssl.SSLContext;
import javax.net.ssl.TrustManager;
import javax.net.ssl.TrustManagerFactory;
import javax.net.ssl.X509TrustManager;

public final class ProvidersHttp {
    public static final BooleanSupplier ALWAYS = () -> false;
    private static final ExecutorService IO = Executors.newCachedThreadPool(r -> {
        Thread t = new Thread(r,"model-ui-upstream"); t.setDaemon(true); return t;
    });
    private final Map<String, HttpClient> clients = new LinkedHashMap<>(8, .75f, true);

    static {
        // JDK HTTP/1.1 默认可在连接失败后重试，模型请求须维持单次派发。
        System.setProperty("jdk.httpclient.disableRetryConnect","true");
        System.setProperty("jdk.httpclient.enableAllMethodRetry","false");
    }

    interface Body<T> { T read(int status, Map<String,List<String>> headers, InputStream in) throws Exception; }
    static String header(Map<String,List<String>> headers, String name) {
        for (var e : headers.entrySet()) if(e.getKey().equalsIgnoreCase(name) && !e.getValue().isEmpty()) return e.getValue().get(0);
        return null;
    }

    private static final class Operation {
        private boolean closed;
        private Runnable pending;

        synchronized CompletableFuture<HttpResponse<InputStream>> dispatch(HttpClient client, HttpRequest request) {
            if (closed) throw new CancellationException();
            var future = client.sendAsync(request, HttpResponse.BodyHandlers.ofInputStream());
            pending = () -> future.cancel(true);
            return future;
        }

        synchronized void track(Runnable cleanup) {
            if(closed) { cleanup.run(); throw new CancellationException(); }
            pending=cleanup;
        }
        synchronized void close() { closed=true; if(pending!=null) { pending.run(); pending=null; } }
    }
    private static void closeQuietly(InputStream in) { try { in.close(); } catch(IOException ignored) {} }

    <T> T request(String method, URI url, URI proxy, Map<String,String> headers, byte[] payload, Duration timeout,
                  BooleanSupplier cancelled, Body<T> decoder) throws IOException {
        if(cancelled.getAsBoolean()) throw new CancellationException();
        RuntimePolicy.destination(url);
        if(proxy!=null)RuntimePolicy.destination(proxy);
        Operation op = new Operation();
        Future<T> work = IO.submit(() -> {
            // JDK HttpClient 原生支持直连和无认证的 HTTP 代理。
            if (proxy==null || (proxy.getScheme().equals("http") && proxy.getRawUserInfo()==null))
                return viaJdk(op, method, url, proxy, headers, payload, timeout, decoder);
            return viaCurl(op, method, url, proxy, headers, payload, timeout, decoder);
        });
        long end=System.nanoTime()+timeout.toNanos();
        try {
            while (true) {
                if(cancelled.getAsBoolean())throw new CancellationException();
                long remain=end-System.nanoTime();
                if(remain<=0)throw new IOException("Upstream timeout");
                try { return work.get(Math.min(TimeUnit.MILLISECONDS.toNanos(90),remain),TimeUnit.NANOSECONDS); }
                catch (TimeoutException pending) { /* 检查取消和整次请求的期限，包括读正文。 */ }
                catch (ExecutionException ex) {
                    Throwable cause=ex.getCause();
                    if(cause instanceof RuntimeException err)throw err;
                    throw new IOException("Upstream transport failed");
                }
            }
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();throw new CancellationException();
        } finally { op.close();work.cancel(true); }
    }

    private synchronized HttpClient client(URI proxy) throws Exception {
        String route=proxy==null?"direct":proxy.toASCIIString();
        HttpClient old=clients.get(route);
        if(old!=null)return old;
        Proxy selected=proxy==null?Proxy.NO_PROXY:new Proxy(Proxy.Type.HTTP,new InetSocketAddress(proxy.getHost(),ProvidersConfig.port(proxy)));
        ProxySelector selector=new ProxySelector() {
            @Override public List<Proxy> select(URI uri){return List.of(selected);}
            @Override public void connectFailed(URI uri,SocketAddress address,IOException error){}
        };
        HttpClient.Builder b=HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(5)).followRedirects(HttpClient.Redirect.NEVER)
            .version(HttpClient.Version.HTTP_1_1).proxy(selector);
        String ca=System.getenv("SSL_CERT_FILE");
        if(ca!=null && !ca.isBlank()) b.sslContext(sslWithCa(Path.of(ca)));
        HttpClient fresh=b.build();
        if(clients.size()>=8)clients.remove(clients.keySet().iterator().next());
        clients.put(route,fresh); return fresh;
    }

    public static SSLContext sslWithCa(Path ca) throws Exception {
        KeyStore trusted=KeyStore.getInstance(KeyStore.getDefaultType());
        trusted.load(null,null);
        try(InputStream in=Files.newInputStream(ca)) {
            int i=0;
            for (Certificate cert: CertificateFactory.getInstance("X.509").generateCertificates(in))trusted.setCertificateEntry("pem-"+(++i),cert);
        }
        TrustManagerFactory supplemental=TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        supplemental.init(trusted);
        TrustManagerFactory system=TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        system.init((KeyStore)null);
        X509TrustManager extra=(X509TrustManager)supplemental.getTrustManagers()[0];
        X509TrustManager standard=(X509TrustManager)system.getTrustManagers()[0];
        X509TrustManager combined=new X509TrustManager() {
            public void checkServerTrusted(X509Certificate[] chain,String auth) throws java.security.cert.CertificateException {
                try{standard.checkServerTrusted(chain,auth);}catch(java.security.cert.CertificateException e){extra.checkServerTrusted(chain,auth);}
            }
            public void checkClientTrusted(X509Certificate[] chain,String auth) throws java.security.cert.CertificateException {standard.checkClientTrusted(chain,auth);}
            public X509Certificate[] getAcceptedIssuers(){return standard.getAcceptedIssuers();}
        };
        SSLContext context=SSLContext.getInstance("TLS");context.init(null,new TrustManager[]{combined},null);return context;
    }

    private <T> T viaJdk(Operation op,String method,URI url,URI proxy,Map<String,String> headers,byte[] data,Duration timeout,Body<T> body) throws Exception {
        HttpRequest.Builder builder=HttpRequest.newBuilder(url).timeout(timeout);
        headers.forEach(builder::header);
        HttpRequest req=builder.method(method,data==null?HttpRequest.BodyPublishers.noBody():HttpRequest.BodyPublishers.ofByteArray(data)).build();
        CompletableFuture<HttpResponse<InputStream>> pending=op.dispatch(client(proxy),req);
        HttpResponse<InputStream> response=pending.get();
        try(InputStream in=response.body()) {
            op.track(()->closeQuietly(in));
            return body.read(response.statusCode(),response.headers().map(),in);
        }
    }

    private static void option(StringBuilder out,String name,String value) {
        out.append(name).append(" = \"");
        for(char c:value.toCharArray()) switch(c) {
            case '"' -> out.append("\\\""); case '\\' -> out.append("\\\\"); case '\t' -> out.append("\\t");
            case '\n' -> out.append("\\n"); case '\r' -> out.append("\\r"); default -> {
                if(c<32 || c==127)throw new IllegalArgumentException("Invalid transport option");out.append(c);
            }
        }
        out.append("\"\n");
    }

    private static <T> T viaCurl(Operation op,String method,URI url,URI proxy,Map<String,String> headers,byte[] data,Duration timeout,Body<T> decoder) throws Exception {
        // 凭据与正文只写匿名管道。禁用 curlrc、代理继承、自动重试、重定向及诊断输出。
        StringBuilder config=new StringBuilder("silent\ngloboff\nno-buffer\ninclude\nsuppress-connect-headers\n");
        option(config,"url",url.toASCIIString());option(config,"request",method);option(config,"proxy",proxy.toASCIIString());
        option(config,"noproxy","");option(config,"retry","0");option(config,"max-redirs","0");option(config,"connect-timeout","5");
        option(config,"max-time",Double.toString(timeout.toMillis()/1000.0));option(config,"proto","=https,http");
        String ca=System.getenv("SSL_CERT_FILE");
        if(ca!=null&&!ca.isBlank()){option(config,"cacert",ca);option(config,"proxy-cacert",ca);}
        for(var h:headers.entrySet()){
            if(h.getValue().chars().anyMatch(c->c<32 || c==127))throw new IOException("Invalid header");
            option(config,"header",h.getKey()+": "+h.getValue());
        }
        if(data!=null)option(config,"data-binary",new String(data,StandardCharsets.UTF_8));
        ProcessBuilder pb=new ProcessBuilder("/usr/bin/curl","--disable","--config","-");
        pb.environment().clear();pb.redirectError(ProcessBuilder.Redirect.DISCARD);
        Process process=pb.start();op.track(process::destroyForcibly);
        try {
            try(OutputStream stdin=process.getOutputStream()){stdin.write(config.toString().getBytes(StandardCharsets.UTF_8));}
            try(BufferedInputStream stdout=new BufferedInputStream(process.getInputStream())) {
                int status;Map<String,List<String>> responseHeaders;
                do {
                    String first=line(stdout);String[] parts=first.split(" ",3);
                    if(parts.length<2 || !parts[0].startsWith("HTTP/"))throw new IOException("Missing HTTP status");
                    status=Integer.parseInt(parts[1]);responseHeaders=new TreeMap<>(String.CASE_INSENSITIVE_ORDER);
                    int total=first.length();
                    for(String h;(h=line(stdout)).length()>0;) {
                        total+=h.length()+2;if(total>65536)throw new IOException("Upstream headers exceed limit");
                        int colon=h.indexOf(':');if(colon<1)throw new IOException("Invalid upstream header");
                        responseHeaders.computeIfAbsent(h.substring(0,colon),key->new ArrayList<>()).add(h.substring(colon+1).strip());
                    }
                } while(status>=100 && status<200 && status!=101);
                // curl 在连接提前断开时用退出码标记失败，即使 stdout 已有看似完整的 JSON。
                InputStream checked=new FilterInputStream(stdout){
                    private int check(int count) throws IOException {
                        if(count<0)try{if(process.waitFor()!=0)throw new IOException("Incomplete upstream response");}
                        catch(InterruptedException ex){Thread.currentThread().interrupt();throw new IOException("Interrupted");}
                        return count;
                    }
                    @Override public int read()throws IOException{return check(super.read());}
                    @Override public int read(byte[] b,int off,int len)throws IOException{return check(super.read(b,off,len));}
                };
                return decoder.read(status,responseHeaders,checked);
            }
        } finally {process.destroyForcibly();}
    }
    private static String line(InputStream in)throws IOException{
        ByteArrayOutputStream buf=new ByteArrayOutputStream();
        for(int b;(b=in.read())>=0;){
            if(b=='\n')return buf.toString(StandardCharsets.ISO_8859_1).replaceFirst("\\r$","");
            if(buf.size()>=16384)throw new IOException("Upstream header too long");
            buf.write(b);
        }
        throw new EOFException("Incomplete upstream headers");
    }
}

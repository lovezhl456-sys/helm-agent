package local.modelui.integration.function;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.IOException;
import java.net.StandardProtocolFamily;
import java.net.UnixDomainSocketAddress;
import java.nio.ByteBuffer;
import java.nio.channels.Channels;
import java.nio.channels.ClosedByInterruptException;
import java.nio.channels.SocketChannel;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.time.Duration;
import java.util.Comparator;
import java.util.concurrent.ScheduledThreadPoolExecutor;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import local.modelui.core.ApiError;
import local.modelui.core.J;

/** 每次调用在单独的系统沙箱中运行，用空环境启动，标准输入只传入绑定的参数和代码。 */
public final class FunctionsRuntime {
    private static final Semaphore SLOTS = new Semaphore(2);
    static final int TIMEOUT = 8;
    private static final int OUTPUT_LIMIT = 96 * 1024;
    private static final String PROFILE = """
        (version 1)
        (deny default)
        (import "dyld-support.sb")
        (allow file-read-metadata (path-ancestors (param "RUNTIME")) (path-ancestors (param "JRE")) (path-ancestors (param "TEMP")))
        (allow process-exec (literal (param "JAVA")))
        (allow signal (target self))
        (allow sysctl-read)
        (allow file-read* file-map-executable (subpath (param "RUNTIME")) (subpath (param "JRE"))
            (subpath "/System/Library") (subpath "/usr/lib")
            (subpath "/usr/share/zoneinfo") (subpath "/usr/share/zoneinfo.default"))
        (allow file-read* file-write* (subpath (param "TEMP")))
        (allow file-read* (literal "/dev/urandom") (literal "/dev/random") (literal "/dev/null")
            (literal "/etc/localtime") (literal "/private/etc/localtime"))
        (allow file-write-data (literal "/dev/null"))
        """;
    private static final String JEP_VERSION = "4.4.0";
    private static final String JEP_DIR = "lib/python3.12/site-packages/jep";

    private static final boolean LINUX = "Linux".equals(System.getProperty("os.name"));
    private static final Path SOCKET = Path.of("/tmp/helm-jep.sock");
    private static final ScheduledThreadPoolExecutor deadline = new ScheduledThreadPoolExecutor(1, task -> {
        Thread timer=new Thread(task,"function-deadline");
        timer.setDaemon(true);
        return timer;
    });
    static { deadline.setRemoveOnCancelPolicy(true); }

    private static ApiError unavailable(){
        return new ApiError(503,"FUNCTION_RUNTIME_UNAVAILABLE","函数执行环境或系统隔离不可用，未允许非隔离执行。");
    }

    /** 只接受入口预先创建、属主为 root 的 Unix 套接字，断线或超时不降级为本地命令。 */
    private static String exchange(byte[] body){
        try {
            if(!Integer.valueOf(0).equals(Files.getAttribute(SOCKET,"unix:uid",LinkOption.NOFOLLOW_LINKS)))
                throw unavailable();
            try(SocketChannel channel=SocketChannel.open(StandardProtocolFamily.UNIX)){
                var close=deadline.schedule(()->{
                    try{channel.close();}catch(IOException ignored){}
                },body.length==0?2:TIMEOUT+2,TimeUnit.SECONDS);
                try{
                    channel.connect(UnixDomainSocketAddress.of(SOCKET));
                    var request=ByteBuffer.allocate(4+body.length).putInt(body.length).put(body).flip();
                    while(request.hasRemaining())channel.write(request);
                    byte[] value=Channels.newInputStream(channel).readNBytes(OUTPUT_LIMIT+4);
                    if(value.length>OUTPUT_LIMIT+3)throw new ApiError(422,"FUNCTION_OUTPUT_LIMIT","函数输出超过限制。");
                    return new String(value,StandardCharsets.UTF_8);
                }finally{
                    close.cancel(false);
                }
            }
        }catch(ClosedByInterruptException e){
            Thread.currentThread().interrupt();
            throw new ApiError(409,"FUNCTION_INTERRUPTED","函数执行已中断。");
        }catch(IOException e){
            throw unavailable();
        }
    }

    private static boolean ready(){
        try{return "READY".equals(exchange(new byte[0]));}
        catch(ApiError ignored){return false;}
    }

    static ObjectNode checkEnvironment(){
        var value=environment();
        if(LINUX&&!value.path("available").asBoolean())throw unavailable();
        return value;
    }

    private static JsonNode isolated(String code,JsonNode input,boolean check){
        var body=J.json(J.obj("code",code,"input",input,"check",check)).getBytes(StandardCharsets.UTF_8);
        String response=exchange(body);
        switch(response){
            case "BUSY" -> throw new ApiError(429,"FUNCTION_BUSY","函数执行位已占用，请稍后再试。");
            case "TIME" -> throw new ApiError(422,"FUNCTION_TIMEOUT","函数执行超时。");
            case "OUTPUT" -> throw new ApiError(422,"FUNCTION_OUTPUT_LIMIT","函数输出超过限制。");
            case "MEMORY" -> throw new ApiError(422,"FUNCTION_MEMORY","函数内存超过 512 MiB。");
            case "INPUT" -> throw ApiError.invalid("函数输入超出限制。");
            default -> {
                if(!response.startsWith("OK "))throw unavailable();
                return decode(response.substring(3));
            }
        }
    }

    private static JsonNode decode(String value){
        JsonNode reply;
        try{reply=J.readTree(value);}catch(IOException e){throw new ApiError(422,"FUNCTION_OUTPUT_INVALID","Python 函数未返回有效结果。");}
        if(reply==null||!reply.path("ok").asBoolean()){
            JsonNode error=reply==null?J.obj():reply;
            String line=error.hasNonNull("line")?"第 "+error.path("line").asText()+" 行 · ":"";
            throw new ApiError(422,"FUNCTION_ERROR",line+error.path("message").asText("无有效回执"));
        }
        return reply.path("result");
    }

    static Path runtime() {
        String home = System.getenv("MODEL_UI_FUNCTION_RUNTIME");
        String jar = System.getProperty("java.class.path");
        return home == null ? Path.of(jar).toAbsolutePath().getParent().resolve("function-jep") : Path.of(home);
    }
    public static ObjectNode environment() {
        Path base = runtime();
        return J.obj("engine","jep","jep",JEP_VERSION,"python","3.12.13",
            "packages",J.obj("pandas","2.2.3","numpy","2.2.4"),"timeoutSeconds",TIMEOUT,
            "available",LINUX?ready():Files.isRegularFile(base.resolve("worker.jar"))
                && Files.isRegularFile(base.resolve(JEP_DIR).resolve("jep-"+JEP_VERSION+".jar"))
                && Files.isRegularFile(base.resolve(JEP_DIR).resolve("libjep.jnilib"))
                && Files.isExecutable(Path.of("/usr/bin/sandbox-exec")));
    }
    static JsonNode run(String code, JsonNode input, boolean check) {
        if (!SLOTS.tryAcquire()) throw new ApiError(429,"FUNCTION_BUSY","函数执行位已占用，请稍后再试。");
        Path temp = null;
        Process process = null;
        try {
            if(LINUX)return isolated(code,input,check);
            Path base = runtime().toRealPath(), jep = base.resolve(JEP_DIR);
            Path jre = Path.of(System.getProperty("java.home")).toRealPath();
            Path javaBin = jre.resolve("bin/java").toRealPath();
            temp = Files.createTempDirectory(Path.of("/private/tmp"),"model-ui-function-").toRealPath();
            var builder = new ProcessBuilder("/usr/bin/sandbox-exec",
                "-D", "JAVA="+javaBin, "-D", "JRE="+jre, "-D", "RUNTIME="+base, "-D", "TEMP="+temp,
                "-p",PROFILE,javaBin.toString(),"-Xms16m","-Xmx64m","-XX:ActiveProcessorCount=1",
                "-XX:-UsePerfData","-XX:+DisableAttachMechanism","-Djava.io.tmpdir="+temp,"-Duser.home="+temp,
                "-cp",base.resolve("worker.jar")+java.io.File.pathSeparator+jep.resolve("jep-"+JEP_VERSION+".jar"),
                "local.modelui.function.FunctionWorker",jep.resolve("libjep.jnilib").toString());
            builder.directory(temp.toFile());
            builder.environment().clear();
            builder.environment().put("HOME",temp.toString());
            builder.environment().put("TMPDIR",temp.toString());
            builder.environment().put("PYTHONHOME",base.toString());
            builder.environment().put("PYTHONDONTWRITEBYTECODE","1");
            builder.environment().put("OPENBLAS_NUM_THREADS","1");
            builder.environment().put("VECLIB_MAXIMUM_THREADS","1");
            builder.environment().put("LANG","en_US.UTF-8");
            builder.redirectErrorStream(true);
            process=builder.start();
            final Process child=process;
            var raw=new AtomicReference<byte[]>();
            Thread reader=new Thread(()->{
                try (var in=child.getInputStream()) {
                    byte[] data=in.readNBytes(OUTPUT_LIMIT+1);
                    raw.set(data);
                    if(data.length>OUTPUT_LIMIT)child.destroyForcibly();
                } catch(IOException ignored){}
            },"function-output");
            reader.setDaemon(true);reader.start();
            byte[] request=J.json(J.obj("code",code,"input",input,"check",check)).getBytes(StandardCharsets.UTF_8);
            Thread writer=new Thread(()->{
                try(var out=child.getOutputStream()){out.write(request);}catch(IOException ignored){}
            },"function-input");
            writer.setDaemon(true);writer.start();
            long deadline=System.nanoTime()+Duration.ofSeconds(TIMEOUT).toNanos();
            while (!child.waitFor(150,TimeUnit.MILLISECONDS)) {
                if (System.nanoTime()>deadline) throw new ApiError(422,"FUNCTION_TIMEOUT","函数执行超时。");
                if (residentBytes(child.pid())>512L*1024*1024) throw new ApiError(422,"FUNCTION_MEMORY","函数内存超过 512 MiB。");
            }
            reader.join(1200);
            byte[] data=raw.get();
            if(data==null || data.length>OUTPUT_LIMIT)throw new ApiError(422,"FUNCTION_OUTPUT_LIMIT","函数输出超过限制。");
            if(child.exitValue()==152 || child.exitValue()==137)throw new ApiError(422,"FUNCTION_TIMEOUT","函数已达到资源或时间限制。");
            String value=new String(data,StandardCharsets.UTF_8).strip();
            if(child.exitValue()!=0 || value.startsWith("sandbox-exec:"))throw new ApiError(503,"FUNCTION_RUNTIME_UNAVAILABLE","沙箱内的 Jep 执行进程未能完成调用。");
            return decode(value);
        } catch(IOException e) {
            throw new ApiError(503,"FUNCTION_RUNTIME_UNAVAILABLE","Python 运行环境或系统沙箱不可用。");
        } catch(InterruptedException e) {
            Thread.currentThread().interrupt();throw new ApiError(409,"FUNCTION_INTERRUPTED","函数执行已中断。");
        } finally {
            if(process!=null && process.isAlive()) {
                process.destroyForcibly();
                try{process.waitFor(1,TimeUnit.SECONDS);}catch(InterruptedException e){Thread.currentThread().interrupt();}
            }
            if(temp!=null) {
                try(var files=Files.walk(temp)){
                    for(Path p:files.sorted(Comparator.reverseOrder()).toList())Files.deleteIfExists(p);
                }catch(IOException e){System.getLogger("functions").log(System.Logger.Level.WARNING,"清理函数临时目录失败。");}
            }
            SLOTS.release();
        }
    }

    // Darwin 对进程地址空间的限制不等于实际内存，从宿主读取常驻内存。
    private static long residentBytes(long pid) throws IOException, InterruptedException {
        Process monitor=new ProcessBuilder("/bin/ps","-o","rss=","-p",Long.toString(pid)).start();
        try {
            if(!monitor.waitFor(350,TimeUnit.MILLISECONDS))throw new IOException("内存采样超时");
            String rss=new String(monitor.getInputStream().readNBytes(32),StandardCharsets.US_ASCII).trim();
            return rss.isEmpty()?0:Long.parseLong(rss)*1024L;
        } finally { if(monitor.isAlive())monitor.destroyForcibly(); }
    }
    private FunctionsRuntime(){}
}

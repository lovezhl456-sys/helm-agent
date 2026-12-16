package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import java.io.IOException;
import java.net.URI;
import java.nio.file.*;
import java.nio.file.attribute.PosixFilePermission;
import java.util.*;

/** 只有服务部署者能配置出站范围。端口是来源的一部分，代理和最终目标分别核验。 */
final class RuntimePolicy {
    private RuntimePolicy(){}

    private static String origin(URI uri){
        String scheme=uri.getScheme().toLowerCase(Locale.ROOT);
        int port=uri.getPort();
        if(port<0)port=switch(scheme){case "http" -> 80;case "https" -> 443;default -> -1;};
        if(!Set.of("http","https","socks5","socks5h").contains(scheme)||port<1||port>65535)
            throw new IllegalArgumentException();
        return scheme+"://"+uri.getHost().toLowerCase(Locale.ROOT)+":"+port;
    }

    private static final boolean FIXTURES_ONLY=Db.probes()&&"1".equals(System.getenv("MODEL_UI_TEST_LOCAL_MODELS_ONLY"));

    private static boolean local(URI target){
        return ProvidersConfig.loopback(target.getHost())||"localhost".equalsIgnoreCase(target.getHost());
    }

    // 只认可隔离启动器登记的临时模型服务。地址取自夹具对象，不能由待测的 model.json 自行声明。
    static void modelDestination(URI target,URI proxy){
        if(!FIXTURES_ONLY)return;
        String fixture=System.getenv("MODEL_UI_TEST_MODEL_ORIGIN");
        String proxies=System.getenv().getOrDefault("MODEL_UI_TEST_PROXY_ORIGINS","");
        if(fixture!=null&&local(target)){
            var expected=URI.create(fixture);
            boolean same=origin(expected).equals(origin(target));
            // 本地代理协议测试通过 SOCKS5h 传递 localhost 主机名。
            if(proxy!=null&&"localhost".equals(target.getHost())&&"socks5h".equals(proxy.getScheme()))
                same="127.0.0.1".equals(expected.getHost())&&expected.getScheme().equals(target.getScheme())
                        &&expected.getPort()==target.getPort();
            if(same&&(proxy==null||local(proxy)&&Arrays.asList(proxies.split(",")).contains(origin(proxy))))return;
        }
        throw new ApiError(403,"TEST_MODEL_BLOCKED","自动化测试只允许本次登记的本机模型替身，未发送请求。");
    }

    static void destination(URI target){
        if(FIXTURES_ONLY&&!local(target))
            throw new ApiError(403,"OUTBOUND_DENIED","自动化测试仅允许本机工具与接口，未发送请求。");
        String configured=System.getenv("MODEL_UI_ALLOWED_ORIGINS");
        if(configured==null)return;
        try{
            var accepted=new HashSet<String>();
            for(var part:configured.split(",")){
                if(part.isBlank())continue;
                URI ref=URI.create(part.strip());
                if(ref.getHost()==null||ref.getScheme()==null||ref.getRawUserInfo()!=null||ref.getRawQuery()!=null
                    ||ref.getRawFragment()!=null||!Set.of("","/").contains(ref.getRawPath()))
                    throw new IllegalArgumentException();
                accepted.add(origin(ref));
            }
            if(!accepted.contains(origin(target)))
                throw new ApiError(403,"OUTBOUND_DENIED","请求来源不在服务允许的出站范围内，未发送请求。");
        }catch(IllegalArgumentException|NullPointerException invalid){
            throw new ApiError(503,"OUTBOUND_CONFIG_INVALID","出站来源配置无效，未发送请求。");
        }
    }

    /** 本地私有文件默认 0600，容器可使用 /run/secrets 下只读挂载的秘密。 */
    static JsonNode mountedJson(String path) throws IOException{
        var file=Path.of(path).toAbsolutePath().normalize();
        if(!Files.isRegularFile(file,LinkOption.NOFOLLOW_LINKS)||Files.size(file)>1024*1024)
            throw new IOException("配置文件不可用");
        var mode=Files.getPosixFilePermissions(file,LinkOption.NOFOLLOW_LINKS);
        if(mode.stream().map(PosixFilePermission::name).anyMatch(n->n.startsWith("GROUP_")||n.startsWith("OTHERS_"))
            && !(file.startsWith("/run/secrets")&&Files.getFileStore(file).isReadOnly()))
            throw new IOException("配置文件应私有或作为只读秘密挂载");
        try(var input=Files.newInputStream(file,LinkOption.NOFOLLOW_LINKS)){
            JsonNode value=J.M.readTree(input);
            if(value==null||!value.isObject())throw new IOException("配置文件格式无效");
            return value;
        }
    }
}

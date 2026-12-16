package local.modelui;

import jakarta.servlet.*;
import jakarta.servlet.http.*;
import java.io.IOException;
import java.net.*;
import java.nio.file.*;
import java.util.*;
import org.springframework.boot.*;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.context.annotation.Bean;
import org.springframework.http.MediaType;

@SpringBootApplication
public class Application {
    static final String PREFIX="/api/model-ui/v1";
    static int port;
    static Path dataDir;

    public static void main(String[] args)throws Exception{
        String bind=System.getenv().getOrDefault("MODEL_UI_BIND","127.0.0.1:8794");
        URI uri=URI.create("http://"+bind);
        String host=uri.getHost();
        if(host==null||uri.getPort()<1||!host.matches("[0-9a-fA-F:.\\[\\]]+")||!InetAddress.getByName(host).isLoopbackAddress())throw new IllegalArgumentException("需要有效的回环监听地址");
        port=uri.getPort();
        dataDir=Path.of(System.getenv().getOrDefault("MODEL_UI_DATA_DIR",Path.of(System.getProperty("user.home"),"Library","Application Support","ModelUI").toString()));
        String job=System.getenv("MODEL_UI_DB_JOB");
        if(job!=null){MySqlJob.run(job);return;}
        System.setProperty("server.address",host);System.setProperty("server.port",Integer.toString(port));
        var app=new SpringApplication(Application.class);
        app.setAddCommandLineProperties(false);
        app.setDefaultProperties(Map.of("spring.main.banner-mode","off","server.shutdown","graceful",
            "spring.lifecycle.timeout-per-shutdown-phase","2s","spring.mvc.async.request-timeout","0","logging.level.root","WARN"));
        app.run(args);
    }
    @Bean(destroyMethod="close") Db database()throws Exception{return new Db(dataDir);}
    @Bean Providers providers(Db db){return new Providers(db);}
    @Bean(destroyMethod="close") Engine engine(Db db,Providers p,Functions functions,Knowledge knowledge,HttpAssets apis){return new Engine(db,p,functions,knowledge,apis);}
    @Bean Workflows workflows(Db db){return new Workflows(db);}
    @Bean Runs runs(Db db,Providers p,Engine engine){return new Runs(db,p,engine);}
    @Bean Logs logs(Db db){return new Logs(db);}
    @Bean FilterRegistrationBean<Filter> teamBoundary(TeamService team){
        var reg=new FilterRegistrationBean<Filter>(new TeamBoundary(team));
        reg.addUrlPatterns(PREFIX+"/*");reg.setAsyncSupported(true);reg.setOrder(1);
        return reg;
    }
    @Bean FilterRegistrationBean<Filter> boundary(){
        FilterRegistrationBean<Filter> reg=new FilterRegistrationBean<>();
        int publicPort=Integer.parseInt(System.getenv().getOrDefault("MODEL_UI_GATEWAY_PORT",Integer.toString(port)));
        if(publicPort<1||publicPort>65535)throw new IllegalArgumentException("本机网关端口无效。");
        reg.setFilter((ServletRequest req,ServletResponse res,FilterChain chain)->{
            var r=(HttpServletRequest)req;var w=(HttpServletResponse)res;
            String host=r.getHeader("Host"),origin=r.getHeader("Origin");
            boolean local=false;
            for(String addr:List.of("127.0.0.1","localhost","[::1]"))if((addr+":"+port).equals(host)||(addr+":8080").equals(host)||(addr+":"+publicPort).equals(host))local=true;
            boolean write=Set.of("POST","PUT","PATCH","DELETE").contains(r.getMethod());
            if(!local||(origin!=null&&!origin.equals("http://"+host))||(write&&origin==null)){
                w.setStatus(403);w.setContentType("application/json;charset=UTF-8");
                w.getWriter().write(J.json(J.obj("error",J.obj("code","ORIGIN_DENIED","message","请从本机同源画布访问。"))));return;
            }
            w.setHeader("Cache-Control","no-store");chain.doFilter(req,res);
        });
        reg.addUrlPatterns(PREFIX+"/*");reg.setAsyncSupported(true);reg.setOrder(0);return reg;
    }
}

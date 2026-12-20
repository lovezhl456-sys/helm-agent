package local.modelui;

import jakarta.servlet.Filter;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletRequest;
import jakarta.servlet.ServletResponse;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.net.InetAddress;
import java.net.URI;
import java.util.List;
import java.util.Map;
import java.util.Set;
import local.modelui.access.TeamAccess;
import local.modelui.access.TeamBoundary;
import local.modelui.access.TeamService;
import local.modelui.agent.AgentRunBindings;
import local.modelui.core.J;
import local.modelui.core.ServerSettings;
import local.modelui.execution.Engine;
import local.modelui.execution.Runs;
import local.modelui.integration.function.Functions;
import local.modelui.integration.http.HttpAssets;
import local.modelui.integration.model.Providers;
import local.modelui.knowledge.Knowledge;
import local.modelui.logs.Logs;
import local.modelui.persistence.Db;
import local.modelui.persistence.MySqlJob;
import local.modelui.quality.QualityTrace;
import local.modelui.quality.retention.ArchiveRetention;
import local.modelui.workflow.Workflows;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.context.annotation.Bean;

@SpringBootApplication
public class Application {
    public static void main(String[] args) throws Exception {
        URI uri = ServerSettings.BIND;
        String host = uri.getHost();
        int port = uri.getPort();
        if (host == null || port < 1 || !host.matches("[0-9a-fA-F:.\\[\\]]+")
                || !InetAddress.getByName(host).isLoopbackAddress()) {
            throw new IllegalArgumentException("需要有效的回环监听地址");
        }
        String job=System.getenv("MODEL_UI_DB_JOB");
        if(job!=null){MySqlJob.run(job);return;}
        System.setProperty("server.address",host);System.setProperty("server.port",Integer.toString(port));
        var app=new SpringApplication(Application.class);
        app.setAddCommandLineProperties(false);
        app.setDefaultProperties(Map.of("spring.main.banner-mode","off","server.shutdown","graceful",
            "spring.lifecycle.timeout-per-shutdown-phase","2s","spring.mvc.async.request-timeout","0","logging.level.root","WARN"));
        app.run(args);
    }
    @Bean(destroyMethod = "close")
    Db database() throws Exception {
        return new Db(ServerSettings.DATA_DIR, QualityTrace::event, TeamAccess::checkCurrent);
    }
    @Bean Providers providers(Db db){return new Providers(db);}
    @Bean(destroyMethod = "close")
    Engine engine(Db db, Providers providers, Functions functions, Knowledge knowledge, HttpAssets apis) {
        return new Engine(db, providers, functions, knowledge, apis, new QualityTrace(db), new ArchiveRetention());
    }
    @Bean Workflows workflows(Db db){return new Workflows(db);}
    @Bean
    Runs runs(Db db, Providers providers, Engine engine) {
        return new Runs(db, providers, engine, new AgentRunBindings());
    }
    @Bean Logs logs(Db db){return new Logs(db);}
    @Bean FilterRegistrationBean<Filter> teamBoundary(TeamService team){
        var reg=new FilterRegistrationBean<Filter>(new TeamBoundary(team));
        reg.addUrlPatterns(ServerSettings.PREFIX+"/*");reg.setAsyncSupported(true);reg.setOrder(1);
        return reg;
    }
    @Bean FilterRegistrationBean<Filter> boundary(){
        FilterRegistrationBean<Filter> reg=new FilterRegistrationBean<>();
        int port = ServerSettings.BIND.getPort();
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
        reg.addUrlPatterns(ServerSettings.PREFIX+"/*");reg.setAsyncSupported(true);reg.setOrder(0);return reg;
    }
}

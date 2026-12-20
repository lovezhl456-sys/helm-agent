package local.modelui.web;

import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import local.modelui.access.TeamAccess;
import local.modelui.agent.AgentTemplate;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.core.ServerSettings;
import local.modelui.execution.Preflight;
import local.modelui.execution.Runs;
import local.modelui.integration.model.Providers;
import local.modelui.persistence.Db;
import local.modelui.web.protocol.ApiSupport;
import local.modelui.workflow.GraphOps;
import local.modelui.workflow.Workflows;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import static local.modelui.core.Checks.decoded;
import static local.modelui.core.Checks.fields;
import static local.modelui.core.Checks.id;
import static local.modelui.core.Checks.positive;
import static local.modelui.core.Checks.uuid;

/** 模板、画布共用的依赖预检。这里只读配置和定义，不向模型、业务接口或工具发送请求。 */
@RestController
@RequestMapping(ServerSettings.PREFIX+"/template-check")
final class TemplateCheck {
    private final Runs runs;
    private final Db db;
    private final Providers providers;

    TemplateCheck(Runs runs, Db db, Providers providers) {
        this.runs = runs;
        this.db = db;
        this.providers = providers;
    }
    @ExceptionHandler(ApiError.class) ResponseEntity<byte[]> error(ApiError e){return ApiSupport.json(e.status,J.obj("error",e.data()));}
    @PostMapping("/run") ResponseEntity<byte[]> run(HttpServletRequest r)throws IOException{
        var body=ApiSupport.body(r);
        TeamAccess.validateBody("/runs",body);
        return ApiSupport.reply(runs.submit(uuid(r.getHeader("Idempotency-Key")),body,null,
            new Preflight.Approval(r.getHeader("X-Preflight"),"yes".equals(r.getHeader("X-External-Consent")))));
    }
    @PostMapping({"","/partial"}) ResponseEntity<byte[]> check(HttpServletRequest r)throws IOException{
        boolean partial=r.getRequestURI().endsWith("/partial");
        var b=ApiSupport.body(r);
        var keys=new ArrayList<>(List.of("graph"));
        if(partial)keys.addAll(List.of("input","selected"));
        if(b.has("workflowId"))keys.addAll(List.of("workflowId","workflowRevision"));
        fields(b,keys.toArray(String[]::new));
        String wf=b.has("workflowId")?uuid(id(b,"workflowId")):null;
        TeamAccess.require(partial?"debug":"view","workflows",wf);
        return ApiSupport.ok(db.read(c->{
            var graph=GraphOps.parse(b.path("graph"));
            if(wf!=null){
                var current=Workflows.current(c,wf);
                if(current.path("revision").asLong()!=positive(b.path("workflowRevision"))
                    ||!J.hash(graph).equals(J.hash(decoded(current,"graph_json"))))throw Workflows.stale();
            }
            AgentTemplate.checkWorkflowResources(c,wf,graph);
            for(var node:graph.path("nodes"))if("flowSlot".equals(node.path("type").asText())){
                TeamAccess.graph(graph);
                AgentTemplate.expandExplicit(c,graph,wf==null?Set.of():Set.of(wf));
                graph=GraphOps.parse(graph);
                break;
            }
            AgentTemplate.prepareRun(c,wf,graph,false);
            var report=Preflight.inspect(c, providers, graph, providers.profile(graph), false);
            if(!partial)return report;
            return Preflight.partial(graph, b, report);
        }));
    }
}

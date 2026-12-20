package local.modelui.web;

import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import java.util.Map;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.core.ServerSettings;
import local.modelui.execution.RunWaiting;
import local.modelui.persistence.Db;
import local.modelui.quality.traffic.QualityExperiments;
import local.modelui.web.protocol.ApiSupport;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping(ServerSettings.PREFIX+"/overview")
final class OverviewApi {
    private final Db db;
    OverviewApi(Db db){this.db=db;}

    @ExceptionHandler(ApiError.class)
    ResponseEntity<byte[]> error(ApiError e){return ApiSupport.json(e.status,J.obj("error",e.data()));}

    @GetMapping("/agents")
    ResponseEntity<byte[]> agents(@RequestParam String ids){
        String[] keys=ids.split(",",-1);
        if(keys.length>100)throw ApiError.invalid("每次最多核对 100 个 Agent。");
        var selected=new java.util.LinkedHashSet<String>();
        for(String key:keys){
            String agent=Checks.uuid(key);
            TeamAccess.require("view","agents",agent);
            selected.add(agent);
        }
        return ApiSupport.ok(db.read(c->{
            var out=J.arr();
            var sql="SELECT a.id,a.workflow_id,w.revision FROM agents a LEFT JOIN workflows w ON w.id=a.workflow_id "+
                "WHERE a.id IN ("+String.join(",",java.util.Collections.nCopies(selected.size(),"?"))+")";
            for(var agent:Db.all(c,sql,selected.toArray())){
                String id=agent.path("id").asText();
                var summary=QualityExperiments.overview(c,id);
                var item=J.obj("agentId",id,"workflowId",agent.get("workflow_id"),"workflowRevision",agent.get("revision"),
                    "stableReleaseId",summary.get("stableReleaseId"));
                var current=summary.path("occupying");
                if(!current.isMissingNode()){
                    item.set("experimentId",current.get("experimentId"));
                    item.set("candidateId",current.get("candidateId"));
                    item.set("activeBps",current.get("activeBps"));
                    item.set("exposureTotal",current.get("exposureTotal"));
                    var pending=current.path("pendingApproval");
                    if(pending.hasNonNull("approvalId")){
                        item.set("approvalId",pending.get("approvalId"));
                        item.set("approvalState",pending.get("status"));
                        item.set("targetBps",pending.get("targetBps"));
                    }
                }
                if(summary.hasNonNull("latestPassed"))item.set("latestPassed",summary.get("latestPassed"));
                out.add(item);
            }
            return J.obj("items",out);
        }));
    }

    @GetMapping
    ResponseEntity<byte[]> overview(@RequestParam Map<String,String> query){
        Overview view=new Overview(query);
        return ApiSupport.ok(db.read(view::read));
    }

    @PostMapping("/waiting/{runId}/owner")
    ResponseEntity<byte[]> assign(@PathVariable String runId,HttpServletRequest request)throws IOException{
        var body=ApiSupport.body(request);
        return ApiSupport.ok(db.tx(c->RunWaiting.assign(c,Checks.uuid(runId),body)));
    }
}

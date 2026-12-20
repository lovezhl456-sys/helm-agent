package local.modelui.agent;

import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import local.modelui.access.TeamAccess;
import local.modelui.access.TeamEvidence;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.core.ServerSettings;
import local.modelui.web.protocol.ApiSupport;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping(ServerSettings.PREFIX+"/agents")
final class AgentApi {
    final Agents agents;
    AgentApi(Agents agents){this.agents=agents;}
    @ExceptionHandler(ApiError.class) ResponseEntity<byte[]> error(ApiError e){return ApiSupport.json(e.status,J.obj("error",e.data()));}
    @GetMapping ResponseEntity<byte[]> list(@RequestParam(defaultValue="") String q){return ApiSupport.ok(TeamAccess.rows(agents.list(q),"agents"));}
    @PostMapping("/template") ResponseEntity<byte[]> template(){return ApiSupport.ok(agents.template());}
    @PostMapping ResponseEntity<byte[]> create(HttpServletRequest r)throws IOException{
        var b=ApiSupport.body(r);return ApiSupport.json(201,agents.save(b.path("id").asText(),b,true,false));
    }
    @GetMapping("/{id}") ResponseEntity<byte[]> get(@PathVariable String id){return ApiSupport.ok(agents.get(id));}
    @PutMapping("/{id}") ResponseEntity<byte[]> save(@PathVariable String id,HttpServletRequest r)throws IOException{return ApiSupport.ok(agents.save(id,ApiSupport.body(r),false,false));}
    @PostMapping("/{id}/preview") ResponseEntity<byte[]> preview(@PathVariable String id,HttpServletRequest r)throws IOException{
        var body=ApiSupport.body(r);
        return ApiSupport.ok(agents.save(id,body,false,body.path("sync").asBoolean(),true));
    }
    @PostMapping("/{id}/sync") ResponseEntity<byte[]> sync(@PathVariable String id,HttpServletRequest r)throws IOException{return ApiSupport.ok(agents.save(id,ApiSupport.body(r),false,true));}
    @PostMapping("/{id}/sessions") ResponseEntity<byte[]> session(@PathVariable String id,HttpServletRequest r)throws IOException{return ApiSupport.json(201,agents.newSession(id,ApiSupport.body(r).path("id").asText()));}
    @GetMapping("/{id}/sessions") ResponseEntity<byte[]> sessions(@PathVariable String id){return ApiSupport.ok(agents.sessions(id));}
    @GetMapping("/{id}/sessions/{s}") ResponseEntity<byte[]> session(@PathVariable String id,@PathVariable String s){var data=agents.sessionView(id,s);return ApiSupport.ok(TeamAccess.current()==null?data:TeamEvidence.display(data));}
    @PostMapping("/{id}/sessions/{s}/turns") ResponseEntity<byte[]> turn(@PathVariable String id,@PathVariable String s,HttpServletRequest r)throws IOException{return ApiSupport.reply(agents.send(id,s,ApiSupport.body(r)));}
}

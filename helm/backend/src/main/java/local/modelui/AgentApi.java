package local.modelui;

import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import org.springframework.web.bind.annotation.*;
import org.springframework.http.ResponseEntity;

@RestController
@RequestMapping(Application.PREFIX+"/agents")
final class AgentApi {
    final Agents agents;
    AgentApi(Agents agents){this.agents=agents;}
    @ExceptionHandler(ApiError.class) ResponseEntity<byte[]> error(ApiError e){return Api.json(e.status,J.obj("error",e.data()));}
    @GetMapping ResponseEntity<byte[]> list(@RequestParam(defaultValue="") String q){return Api.ok(TeamAccess.rows(agents.list(q),"agents"));}
    @PostMapping("/template") ResponseEntity<byte[]> template(){return Api.ok(agents.template());}
    @PostMapping ResponseEntity<byte[]> create(HttpServletRequest r)throws IOException{
        var b=Api.body(r);return Api.json(201,agents.save(b.path("id").asText(),b,true,false));
    }
    @GetMapping("/{id}") ResponseEntity<byte[]> get(@PathVariable String id){return Api.ok(agents.get(id));}
    @PutMapping("/{id}") ResponseEntity<byte[]> save(@PathVariable String id,HttpServletRequest r)throws IOException{return Api.ok(agents.save(id,Api.body(r),false,false));}
    @PostMapping("/{id}/preview") ResponseEntity<byte[]> preview(@PathVariable String id,HttpServletRequest r)throws IOException{
        var body=Api.body(r);
        return Api.ok(agents.save(id,body,false,body.path("sync").asBoolean(),true));
    }
    @PostMapping("/{id}/sync") ResponseEntity<byte[]> sync(@PathVariable String id,HttpServletRequest r)throws IOException{return Api.ok(agents.save(id,Api.body(r),false,true));}
    @PostMapping("/{id}/sessions") ResponseEntity<byte[]> session(@PathVariable String id,HttpServletRequest r)throws IOException{return Api.json(201,agents.newSession(id,Api.body(r).path("id").asText()));}
    @GetMapping("/{id}/sessions") ResponseEntity<byte[]> sessions(@PathVariable String id){return Api.ok(agents.sessions(id));}
    @GetMapping("/{id}/sessions/{s}") ResponseEntity<byte[]> session(@PathVariable String id,@PathVariable String s){var data=agents.sessionView(id,s);return Api.ok(TeamAccess.current()==null?data:TeamEvidence.display(data));}
    @PostMapping("/{id}/sessions/{s}/turns") ResponseEntity<byte[]> turn(@PathVariable String id,@PathVariable String s,HttpServletRequest r)throws IOException{return Api.reply(agents.send(id,s,Api.body(r)));}
}

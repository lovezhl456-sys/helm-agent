package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import org.springframework.context.event.ContextClosedEvent;
import org.springframework.context.event.EventListener;
import org.springframework.http.*;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.servlet.mvc.method.annotation.StreamingResponseBody;
import static local.modelui.Checks.*;

@RestController
@RequestMapping(Application.PREFIX)
class Api {
    final Db db;final Providers providers;final Engine engine;final Runs runs;final Workflows workflows;final Logs logs;
    volatile boolean closing;
    Api(Db db,Providers providers,Engine engine,Runs runs,Workflows workflows,Logs logs){
        this.db=db;this.providers=providers;this.engine=engine;this.runs=runs;this.workflows=workflows;this.logs=logs;
    }
    @EventListener(ContextClosedEvent.class) void closing(){closing=true;synchronized(db){db.notifyAll();}}
    static JsonNode body(HttpServletRequest request)throws IOException {
        String type=request.getContentType();
        if(type==null||!type.split(";",2)[0].strip().equalsIgnoreCase("application/json"))throw new ApiError(415,"UNSUPPORTED_MEDIA_TYPE","需要 application/json。");
        int limit=1024*1024;
        if(request.getContentLengthLong()>limit)throw new ApiError(413,"LIMIT_EXCEEDED","请求体超过限制。");
        byte[] raw=request.getInputStream().readNBytes(limit+1);
        if(raw.length>limit)throw new ApiError(413,"LIMIT_EXCEEDED","请求体超过限制。");
        try{
            String route=request.getRequestURI().substring(Application.PREFIX.length());
            JsonNode n=route.equals("/model-settings")
                    ?J.M.readerFor(JsonNode.class).with(com.fasterxml.jackson.databind.DeserializationFeature.FAIL_ON_READING_DUP_TREE_KEY).readValue(raw)
                    :J.M.readTree(raw);
            if(n==null||n.isMissingNode())throw new IOException();
            TeamAccess.validateBody(route,n);return n;}
        catch(IOException e){throw ApiError.invalid("请求须为有效 JSON。");}
    }
    static ResponseEntity<byte[]> json(int status,JsonNode value){
        return ResponseEntity.status(status).contentType(MediaType.APPLICATION_JSON).body(J.json(value).getBytes(StandardCharsets.UTF_8));
    }
    static ResponseEntity<byte[]> ok(JsonNode value){return json(200,value);}
    static ResponseEntity<byte[]> reply(Reply r){return json(r.status(),r.data());}
    @ExceptionHandler(ApiError.class) ResponseEntity<byte[]> error(ApiError e){
        var b=ResponseEntity.status(e.status).contentType(MediaType.APPLICATION_JSON);
        if(e.status==429)b.header("Retry-After","1");
        return b.body(J.json(J.obj("error",e.data())).getBytes(StandardCharsets.UTF_8));
    }
    @GetMapping("/model-capabilities") ResponseEntity<byte[]> outputModes(){return ok(ProvidersConfig.load(db.dir).outputModes());}
    @GetMapping("/model-settings") ResponseEntity<byte[]> modelSettings(){return ok(ModelSettings.read(db));}
    @PutMapping("/model-settings") ResponseEntity<byte[]> saveModelSettings(HttpServletRequest r)throws IOException {
        return ok(ModelSettings.update(db,body(r)));
    }
    @GetMapping("/health") ResponseEntity<byte[]> health(){
        boolean ready;
        try { ready=db.ready(); } catch(ApiError unavailable){ready=false;}
        var h=providers.health();h.put("database",db.engine()).put("readReady",ready).put("writeReady",ready&&!db.verifying()&&!db.draining());h.withObjectProperty("capabilities").put("team",TeamAccess.current()!=null);h.withObjectProperty("capabilities").put("catalog",true).put("preflight",true).put("resourceImpact",true);h.put("status",ready?"ready":"unavailable");h.put("apiVersion","v1");h.put("engineVersion","v1.0");h.put("implementation","java-spring-boot");
        h.withObjectProperty("capabilities").put("operations",TeamAccess.allowed("manage",null,null));
        h.withObjectProperty("capabilities").put("modelSettings",TeamAccess.allowed("manage","models",null));
        if(!ready&&db.draining()&&db.engine().equals("mysql"))h.put("code","MYSQL_FENCE_LOST");
        return json(ready?200:503,h);
    }
    @GetMapping("/workflows") ResponseEntity<byte[]> workflows(@RequestParam Map<String,String> q){return ok(workflows.list(q));}
    @PostMapping("/workflows") ResponseEntity<byte[]> createWorkflow(HttpServletRequest r)throws IOException{return reply(workflows.create(uuid(r.getHeader("Idempotency-Key")),body(r)));}
    @GetMapping("/workflows/{id}") ResponseEntity<byte[]> workflow(@PathVariable String id){return ok(workflows.get(id));}
    @RequestMapping(value="/workflows/{id}",method={RequestMethod.PUT,RequestMethod.PATCH,RequestMethod.DELETE})
    ResponseEntity<byte[]> edit(@PathVariable String id,HttpServletRequest r)throws IOException{return ok(workflows.edit(r.getMethod(),id,body(r)));}
    @PostMapping("/runs") ResponseEntity<byte[]> submit(HttpServletRequest r)throws IOException{return reply(runs.submit(uuid(r.getHeader("Idempotency-Key")),body(r)));}
    @GetMapping("/runs") ResponseEntity<byte[]> list(@RequestParam Map<String,String> q){return ok(runs.list(q));}
    @GetMapping("/runs/{id}") ResponseEntity<byte[]> snapshot(@PathVariable String id){return ok(protectedView(id,runs.snapshot(id)));}
    @GetMapping("/runs/{id}/nodes/{node}") ResponseEntity<byte[]> node(@PathVariable String id,@PathVariable String node){return ok(protectedView(id,runs.detail(id,node)));}
    @PostMapping("/runs/{id}/cancel") ResponseEntity<byte[]> cancel(@PathVariable String id,HttpServletRequest r)throws IOException{fields(body(r));return ok(engine.cancel(id));}
    @PostMapping("/runs/{id}/approvals/{a}/decision") ResponseEntity<byte[]> decide(@PathVariable String id,@PathVariable String a,HttpServletRequest r)throws IOException{
        var b=body(r);fields(b,"decision");String decision=b.path("decision").asText("");
        if(!Set.of("approve","reject").contains(decision))throw ApiError.invalid("审批决定应为 approve 或 reject。");
        return ok(protectedView(id,engine.decide(id,a,decision.equals("approve"))));
    }
    @PostMapping("/runs/{id}/breakpoints/{edge}/release") ResponseEntity<byte[]> release(@PathVariable String id,@PathVariable String edge,HttpServletRequest r)throws IOException{fields(body(r));return ok(engine.releaseEdge(id,edge));}
    @GetMapping("/node-logs") ResponseEntity<byte[]> nodeLogs(@RequestParam Map<String,String> q){return ok(QualityEvidencePolicy.view(logs.nodes(q)));}
    @GetMapping("/request-logs") ResponseEntity<byte[]> requestLogs(@RequestParam Map<String,String> q){return ok(QualityEvidencePolicy.view(logs.requests(q)));}
    @GetMapping("/request-logs/{id}") ResponseEntity<byte[]> trace(@PathVariable String id,@RequestParam Map<String,String> q){return ok(protectedView(id,logs.trace(id,q)));}
    @GetMapping("/runs/{id}/timeline") ResponseEntity<byte[]> timeline(@PathVariable String id,@RequestParam Map<String,String> q){return ok(protectedView(id,logs.timeline(id,q)));}
    @GetMapping("/mcp/servers") ResponseEntity<byte[]> servers(){return ok(TeamAccess.rows(providers.servers(),"mcp"));}
    @PostMapping("/mcp/servers") ResponseEntity<byte[]> addServer(HttpServletRequest r)throws IOException{return ok(providers.create(body(r)));}
    @PutMapping("/mcp/servers/{id}") ResponseEntity<byte[]> updateServer(@PathVariable String id,HttpServletRequest r)throws IOException{return ok(providers.update(id,body(r)));}
    @DeleteMapping("/mcp/servers/{id}") ResponseEntity<byte[]> removeServer(@PathVariable String id,HttpServletRequest r)throws IOException{return ok(providers.remove(id,body(r)));}
    @PostMapping("/mcp/discover") ResponseEntity<byte[]> discover(HttpServletRequest r)throws IOException{return ok(providers.discover(body(r)));}
    @PostMapping("/canvas/generate") ResponseEntity<byte[]> generate(HttpServletRequest r)throws IOException{return ok(providers.generate(body(r)));}
    private boolean protectedRun(String id){
        return db.read(c->Db.one(c,"SELECT 1 FROM quality_requests WHERE id=?",id)!=null);
    }
    private JsonNode protectedView(String id,JsonNode data){
        return TeamAccess.current()!=null||protectedRun(id)?TeamEvidence.display(data):data;
    }
    @GetMapping("/runs/{id}/events") ResponseEntity<StreamingResponseBody> events(@PathVariable String id,HttpServletRequest r,HttpServletResponse response){
        String raw=Optional.ofNullable(r.getHeader("Last-Event-ID")).orElse(Optional.ofNullable(r.getParameter("after")).orElse("0"));
        long after;
        try{if(!raw.matches("[0-9]+"))throw new NumberFormatException();after=Long.parseLong(raw);}
        catch(NumberFormatException e){throw new ApiError(400,"CURSOR_INVALID","事件游标应为非负整数。");}
        var h=db.read(c->Runs.head(c,id));long last=h.path("last_seq").asLong();
        if(after>last)throw Logs.ahead();if(after==last&&h.hasNonNull("terminal_ms"))return ResponseEntity.noContent().build();
        var viewer=TeamAccess.current();
        return ResponseEntity.ok().contentType(MediaType.TEXT_EVENT_STREAM).header("X-Accel-Buffering","no").header("Cache-Control","no-cache, no-transform").body(out->stream(id,after,out,response,viewer));
    }
    void stream(String run,long seq,OutputStream out,HttpServletResponse response,TeamAccess.Principal viewer)throws IOException {
        // Spring 7 的消息体流默认不向网络 flush。等待审批时也须立即送出响应头和已提交事件。
        boolean mask=viewer!=null||protectedRun(run);
        response.flushBuffer();long heartbeat=System.nanoTime();
        while(!closing&&!Thread.currentThread().isInterrupted()){
            if(viewer!=null)try{db.read(c->{TeamAccess.checkRevision(c,viewer);return null;});}
            catch(ApiError revoked){return;}
            final long pos=seq,version=db.changes();
            var rows=db.read(c->Db.all(c,"SELECT * FROM run_events WHERE run_id=? AND seq>? ORDER BY seq LIMIT 100",run,pos));
            if(!rows.isEmpty()){
                for(var row:rows){
                    seq=row.path("seq").asLong();String kind=id(row,"kind");
                    var data=J.obj("seq",seq,"runId",run,"at",Checks.stamp(row,"at_ms"),"kind",kind,"data",decoded(row,"payload_json"));
                    if(row.hasNonNull("node_id"))data.set("nodeId",row.get("node_id"));if(row.hasNonNull("edge_id"))data.set("edgeId",row.get("edge_id"));
                    out.write(("id: "+seq+"\nevent: "+kind+"\ndata: "+J.json(mask?TeamEvidence.display(data,viewer!=null&&!viewer.has("evidence")):data)+"\n\n").getBytes(StandardCharsets.UTF_8));response.flushBuffer();
                    if(Set.of("run.succeeded","run.failed","run.cancelled").contains(kind))return;
                }
                continue;
            }
            if(System.nanoTime()-heartbeat>=15_000_000_000L){
                out.write(": heartbeat\n\n".getBytes(StandardCharsets.UTF_8));response.flushBuffer();heartbeat=System.nanoTime();
                if(db.read(c->Db.one(c,"SELECT 1 FROM runs WHERE id=?",run))==null)return;
            }
            try{db.awaitChange(version,2000);}catch(InterruptedException e){Thread.currentThread().interrupt();return;}
        }
    }
}

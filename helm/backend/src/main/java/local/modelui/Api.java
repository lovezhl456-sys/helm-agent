package local.modelui;

import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.TimeUnit;
import org.springframework.context.event.ContextClosedEvent;
import org.springframework.context.event.EventListener;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.servlet.mvc.method.annotation.StreamingResponseBody;
import static local.modelui.Checks.*;

@RestController
@RequestMapping(Application.PREFIX)
class Api {
    private static final int MAX_BODY_BYTES = 1024 * 1024;
    private static final long HEARTBEAT_NANOS = TimeUnit.SECONDS.toNanos(15);
    private static final long EVENT_WAIT_MS = 2000;
    private static final Set<String> TERMINAL_EVENTS = Set.of("run.succeeded", "run.failed", "run.cancelled");

    final Db db;
    final Providers providers;
    final Engine engine;
    final Runs runs;
    final Workflows workflows;
    final Logs logs;
    volatile boolean closing;

    Api(Db db, Providers providers, Engine engine, Runs runs, Workflows workflows, Logs logs) {
        this.db = db;
        this.providers = providers;
        this.engine = engine;
        this.runs = runs;
        this.workflows = workflows;
        this.logs = logs;
    }

    @EventListener(ContextClosedEvent.class)
    void closing() {
        closing = true;
        synchronized (db) {
            db.notifyAll();
        }
    }

    static JsonNode body(HttpServletRequest request) throws IOException {
        String type = request.getContentType();
        if (type == null || !type.split(";", 2)[0].strip().equalsIgnoreCase("application/json")) {
            throw new ApiError(415, "UNSUPPORTED_MEDIA_TYPE", "需要 application/json。");
        }

        // 分块传输可能没有 Content-Length，实际读取时仍要限制字节数。
        if (request.getContentLengthLong() > MAX_BODY_BYTES) throw bodyTooLarge();
        byte[] raw = request.getInputStream().readNBytes(MAX_BODY_BYTES + 1);
        if (raw.length > MAX_BODY_BYTES) throw bodyTooLarge();

        String route = request.getRequestURI().substring(Application.PREFIX.length());
        try {
            // 仅模型设置拒绝重复键，防止同一供应商的配置被后续字段静默覆盖。
            JsonNode data = route.equals("/model-settings")
                    ? J.M.readerFor(JsonNode.class).with(DeserializationFeature.FAIL_ON_READING_DUP_TREE_KEY).readValue(raw)
                    : J.M.readTree(raw);
            if (data == null || data.isMissingNode()) throw new IOException();
            TeamAccess.validateBody(route, data);
            return data;
        } catch (IOException e) {
            throw ApiError.invalid("请求须为有效 JSON。");
        }
    }

    private static ApiError bodyTooLarge() {
        return new ApiError(413, "LIMIT_EXCEEDED", "请求体超过限制。");
    }

    static ResponseEntity<byte[]> json(int status, JsonNode value) {
        return ResponseEntity.status(status).contentType(MediaType.APPLICATION_JSON)
                .body(J.json(value).getBytes(StandardCharsets.UTF_8));
    }

    static ResponseEntity<byte[]> ok(JsonNode value) {
        return json(200, value);
    }

    static ResponseEntity<byte[]> reply(Reply result) {
        return json(result.status(), result.data());
    }

    @ExceptionHandler(ApiError.class)
    ResponseEntity<byte[]> error(ApiError error) {
        var response = ResponseEntity.status(error.status).contentType(MediaType.APPLICATION_JSON);
        if (error.status == 429) response.header("Retry-After", "1");
        return response.body(J.json(J.obj("error", error.data())).getBytes(StandardCharsets.UTF_8));
    }

    @GetMapping("/model-capabilities")
    ResponseEntity<byte[]> outputModes() {
        return ok(ProvidersConfig.load(db.dir).outputModes());
    }

    @GetMapping("/model-settings")
    ResponseEntity<byte[]> modelSettings() {
        return ok(ModelSettings.read(db));
    }

    @PutMapping("/model-settings")
    ResponseEntity<byte[]> saveModelSettings(HttpServletRequest request) throws IOException {
        return ok(ModelSettings.update(db, body(request)));
    }

    @GetMapping("/health")
    ResponseEntity<byte[]> health() {
        boolean ready;
        try {
            ready = db.ready();
        } catch (ApiError unavailable) {
            ready = false;
        }
        var health = providers.health();
        health.put("database", db.engine())
                .put("readReady", ready)
                .put("writeReady", ready && !db.verifying() && !db.draining());

        var capabilities = health.withObjectProperty("capabilities");
        capabilities.put("team", TeamAccess.current() != null)
                .put("catalog", true)
                .put("preflight", true)
                .put("resourceImpact", true);
        health.put("status", ready ? "ready" : "unavailable")
                .put("apiVersion", "v1")
                .put("engineVersion", "v1.0")
                .put("implementation", "java-spring-boot");
        capabilities.put("operations", TeamAccess.allowed("manage", null, null))
                .put("modelSettings", TeamAccess.allowed("manage", "models", null));
        if (!ready && db.draining() && db.engine().equals("mysql")) health.put("code", "MYSQL_FENCE_LOST");
        return json(ready ? 200 : 503, health);
    }

    @GetMapping("/workflows")
    ResponseEntity<byte[]> workflows(@RequestParam Map<String, String> query) {
        return ok(workflows.list(query));
    }

    @PostMapping("/workflows")
    ResponseEntity<byte[]> createWorkflow(HttpServletRequest request) throws IOException {
        return reply(workflows.create(uuid(request.getHeader("Idempotency-Key")), body(request)));
    }

    @GetMapping("/workflows/{id}")
    ResponseEntity<byte[]> workflow(@PathVariable String id) {
        return ok(workflows.get(id));
    }

    @RequestMapping(value="/workflows/{id}", method={RequestMethod.PUT, RequestMethod.PATCH, RequestMethod.DELETE})
    ResponseEntity<byte[]> edit(@PathVariable String id, HttpServletRequest request) throws IOException {
        return ok(workflows.edit(request.getMethod(), id, body(request)));
    }

    @PostMapping("/runs")
    ResponseEntity<byte[]> submit(HttpServletRequest request) throws IOException {
        return reply(runs.submit(uuid(request.getHeader("Idempotency-Key")), body(request)));
    }

    @GetMapping("/runs")
    ResponseEntity<byte[]> list(@RequestParam Map<String, String> query) {
        return ok(runs.list(query));
    }

    @GetMapping("/runs/{id}")
    ResponseEntity<byte[]> snapshot(@PathVariable String id) {
        return ok(protectedView(id, runs.snapshot(id)));
    }

    @GetMapping("/runs/{id}/nodes/{node}")
    ResponseEntity<byte[]> node(@PathVariable String id, @PathVariable String node) {
        return ok(protectedView(id, runs.detail(id, node)));
    }

    @PostMapping("/runs/{id}/cancel")
    ResponseEntity<byte[]> cancel(@PathVariable String id, HttpServletRequest request) throws IOException {
        fields(body(request));
        return ok(engine.cancel(id));
    }

    @PostMapping("/runs/{id}/approvals/{a}/decision")
    ResponseEntity<byte[]> decide(@PathVariable String id, @PathVariable("a") String approvalId,
                                  HttpServletRequest request) throws IOException {
        var data = body(request);
        fields(data, "decision");
        String decision = data.path("decision").asText("");
        if (!Set.of("approve", "reject").contains(decision)) {
            throw ApiError.invalid("审批决定应为 approve 或 reject。");
        }
        return ok(protectedView(id, engine.decide(id, approvalId, decision.equals("approve"))));
    }

    @PostMapping("/runs/{id}/breakpoints/{edge}/release")
    ResponseEntity<byte[]> release(@PathVariable String id, @PathVariable String edge,
                                   HttpServletRequest request) throws IOException {
        fields(body(request));
        return ok(engine.releaseEdge(id, edge));
    }

    @GetMapping("/node-logs")
    ResponseEntity<byte[]> nodeLogs(@RequestParam Map<String, String> query) {
        return ok(QualityEvidencePolicy.view(logs.nodes(query)));
    }

    @GetMapping("/request-logs")
    ResponseEntity<byte[]> requestLogs(@RequestParam Map<String, String> query) {
        return ok(QualityEvidencePolicy.view(logs.requests(query)));
    }

    @GetMapping("/request-logs/{id}")
    ResponseEntity<byte[]> trace(@PathVariable String id, @RequestParam Map<String, String> query) {
        return ok(protectedView(id, logs.trace(id, query)));
    }

    @GetMapping("/runs/{id}/timeline")
    ResponseEntity<byte[]> timeline(@PathVariable String id, @RequestParam Map<String, String> query) {
        return ok(protectedView(id, logs.timeline(id, query)));
    }

    @GetMapping("/mcp/servers")
    ResponseEntity<byte[]> servers() {
        return ok(TeamAccess.rows(providers.servers(), "mcp"));
    }

    @PostMapping("/mcp/servers")
    ResponseEntity<byte[]> addServer(HttpServletRequest request) throws IOException {
        return ok(providers.create(body(request)));
    }

    @PutMapping("/mcp/servers/{id}")
    ResponseEntity<byte[]> updateServer(@PathVariable String id, HttpServletRequest request) throws IOException {
        return ok(providers.update(id, body(request)));
    }

    @DeleteMapping("/mcp/servers/{id}")
    ResponseEntity<byte[]> removeServer(@PathVariable String id, HttpServletRequest request) throws IOException {
        return ok(providers.remove(id, body(request)));
    }

    @PostMapping("/mcp/discover")
    ResponseEntity<byte[]> discover(HttpServletRequest request) throws IOException {
        return ok(providers.discover(body(request)));
    }

    @PostMapping("/canvas/generate")
    ResponseEntity<byte[]> generate(HttpServletRequest request) throws IOException {
        return ok(providers.generate(body(request)));
    }

    private boolean protectedRun(String id) {
        return db.read(c -> Db.one(c, "SELECT 1 FROM quality_requests WHERE id=?", id) != null);
    }

    private JsonNode protectedView(String id, JsonNode data) {
        boolean mask = TeamAccess.current() != null || protectedRun(id);
        return mask ? TeamEvidence.display(data) : data;
    }

    @GetMapping("/runs/{id}/events")
    ResponseEntity<StreamingResponseBody> events(@PathVariable String id, HttpServletRequest request,
                                                  HttpServletResponse response) {
        long after = resumePosition(request);
        var run = db.read(c -> Runs.head(c, id));
        long last = run.path("last_seq").asLong();
        if (after > last) throw Logs.ahead();
        if (after == last && run.hasNonNull("terminal_ms")) return ResponseEntity.noContent().build();

        // 在请求线程捕获当前身份。异步写流时需要用它重新检查权限修订。
        var viewer = TeamAccess.current();
        return ResponseEntity.ok().contentType(MediaType.TEXT_EVENT_STREAM)
                .header("X-Accel-Buffering", "no")
                .header("Cache-Control", "no-cache, no-transform")
                .body(out -> stream(id, after, out, response, viewer));
    }

    private static long resumePosition(HttpServletRequest request) {
        // 自动重连时 Last-Event-ID 比初次打开页面时的 after 更新。
        String raw = Optional.ofNullable(request.getHeader("Last-Event-ID"))
                .orElse(Optional.ofNullable(request.getParameter("after")).orElse("0"));
        try {
            if (!raw.matches("[0-9]+")) throw new NumberFormatException();
            return Long.parseLong(raw);
        } catch (NumberFormatException e) {
            throw new ApiError(400, "CURSOR_INVALID", "事件游标应为非负整数。");
        }
    }

    void stream(String run, long seq, OutputStream out, HttpServletResponse response,
                TeamAccess.Principal viewer) throws IOException {
        boolean mask = viewer != null || protectedRun(run);
        // Spring 7 的消息体流默认不向网络 flush。等待审批时也须立即送出响应头和已提交事件。
        response.flushBuffer();
        long heartbeat = System.nanoTime();
        while (!closing && !Thread.currentThread().isInterrupted()) {
            if (!canContinue(viewer)) return;

            // 先取变更号再查事件。若查询和等待之间有新提交，awaitChange 会直接返回。
            long after = seq;
            long version = db.changes();
            var rows = db.read(c -> Db.all(c,
                    "SELECT * FROM run_events WHERE run_id=? AND seq>? ORDER BY seq LIMIT 100", run, after));
            if (!rows.isEmpty()) {
                for (var row : rows) {
                    seq = row.path("seq").asLong();
                    String kind = id(row, "kind");
                    var event = J.obj("seq", seq, "runId", run, "at", Checks.stamp(row, "at_ms"),
                            "kind", kind, "data", decoded(row, "payload_json"));
                    if (row.hasNonNull("node_id")) event.set("nodeId", row.get("node_id"));
                    if (row.hasNonNull("edge_id")) event.set("edgeId", row.get("edge_id"));
                    JsonNode data = mask ? TeamEvidence.display(event, viewer != null && !viewer.has("evidence")) : event;
                    String frame = "id: " + seq + "\nevent: " + kind + "\ndata: " + J.json(data) + "\n\n";
                    out.write(frame.getBytes(StandardCharsets.UTF_8));
                    response.flushBuffer();
                    if (TERMINAL_EVENTS.contains(kind)) return;
                }
                continue;
            }

            if (System.nanoTime() - heartbeat >= HEARTBEAT_NANOS) {
                out.write(": heartbeat\n\n".getBytes(StandardCharsets.UTF_8));
                response.flushBuffer();
                heartbeat = System.nanoTime();
                if (db.read(c -> Db.one(c, "SELECT 1 FROM runs WHERE id=?", run)) == null) return;
            }
            try {
                db.awaitChange(version, EVENT_WAIT_MS);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                return;
            }
        }
    }

    private boolean canContinue(TeamAccess.Principal viewer) {
        if (viewer == null) return true;
        try {
            db.read(c -> {
                TeamAccess.checkRevision(c, viewer);
                return null;
            });
            return true;
        } catch (ApiError revoked) {
            return false;
        }
    }
}

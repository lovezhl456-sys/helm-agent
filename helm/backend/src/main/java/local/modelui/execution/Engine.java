package local.modelui.execution;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.CancellationException;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.execution.trace.RunRetention;
import local.modelui.execution.trace.RunTrace;
import local.modelui.integration.function.Functions;
import local.modelui.integration.http.HttpAssets;
import local.modelui.integration.model.Providers;
import local.modelui.knowledge.Knowledge;
import local.modelui.persistence.Db;
import local.modelui.persistence.QualityProbe;
import local.modelui.persistence.RunState;
import local.modelui.resources.history.ResourceEvidence;
import local.modelui.workflow.AgentScopes;
import local.modelui.workflow.GeneralWorkflows;
import local.modelui.workflow.GraphOps;
import local.modelui.workflow.NodeFields;

public final class Engine implements AutoCloseable {
    private static final System.Logger LOG = System.getLogger(Engine.class.getName());
    private final Db db;
    private final RunTrace trace;
    private final RunRetention retention;
    private final EngineTransitions states;
    private final EngineModel models;
    final RunCapacity capacity = new RunCapacity();

    public RunCapacity capacity() { return capacity; }

    private final Pool online = new Pool(RunCapacity.Lane.ONLINE,capacity.limits.onlineWorkers(),capacity.limits.onlineBranches());
    private final Pool debug = new Pool(RunCapacity.Lane.DEBUG,capacity.limits.debugWorkers(),capacity.limits.debugBranches());
    private final ScheduledExecutorService maintenance = Executors.newSingleThreadScheduledExecutor(factory("model-ui-retention"));
    private final Map<String, Lease> active = new ConcurrentHashMap<>();
    private final AtomicBoolean started = new AtomicBoolean();
    private final AtomicBoolean closed = new AtomicBoolean();

    private final Functions functions;
    private final Knowledge knowledge;
    final HttpAssets apis;

    public Engine(Db db, Providers providers, Functions functions, Knowledge knowledge, HttpAssets apis,
                  RunTrace trace, RunRetention retention) {
        this.functions = functions;
        this.knowledge = knowledge;
        this.apis = apis;
        this.db = db;
        this.trace = trace;
        this.retention = retention;
        this.states = new EngineTransitions(db, trace, retention);
        this.models = new EngineModel(db, providers);
    }

    private static java.util.concurrent.ThreadFactory factory(String name) {
        return action -> {
            Thread thread = new Thread(action, name);
            thread.setDaemon(true);
            return thread;
        };
    }

    public ObjectNode capacitySnapshot(java.sql.Connection c) throws java.sql.SQLException {
        return capacity.snapshot(c, retention);
    }

    private final class Pool {
        final RunCapacity.Lane lane;
        final int size;
        final ExecutorService workers,parallel;
        Pool(RunCapacity.Lane lane,int size,int branches) {
            this.lane=lane;
            this.size=size;
            workers=new ThreadPoolExecutor(size,size,0L,TimeUnit.MILLISECONDS,new ArrayBlockingQueue<>(size),
                    factory("model-ui-runner-"+lane.name));
            // GraphOps 限制每张图最多 128 个节点，每个执行线程同时只派一组分支。
            parallel=new ThreadPoolExecutor(branches,branches,0L,TimeUnit.MILLISECONDS,new ArrayBlockingQueue<>(size*128),
                    factory("model-ui-branch-"+lane.name));
        }
        void start() {
            for(int i=0;i<size;i++)workers.execute(()->worker(this));
        }
    }

    static final class Lease {
        private volatile boolean stopped;
        private final Set<Thread> external = new HashSet<>();

        boolean cancelled() {
            return stopped;
        }

        void check() {
            if (stopped) throw new CancellationException();
        }

        synchronized void beginExternal() {
            check();
            external.add(Thread.currentThread());
        }

        synchronized void endExternal() {
            external.remove(Thread.currentThread());
            // 线程随后可能领取其他运行，先清理本次模型中断的标志。
            Thread.interrupted();
        }

        synchronized void cancel() {
            stopped = true;
            external.forEach(Thread::interrupt);
            notifyAll();
        }

        synchronized void awaitCancellation() {
            while (!stopped) {
                try {
                    wait();
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    throw new CancellationException();
                }
            }
            throw new CancellationException();
        }
    }

    record Result(ObjectNode output, List<String> taken) {}
    private record Loaded(JsonNode graph, String question, JsonNode profile,
                          Set<String> completed, Map<String, JsonNode> values, Set<String> taken,
                          Set<String> interruptedModels) {}

    public void start() {
        if (closed.get()) throw new IllegalStateException("运行引擎已关闭。");
        if (!started.compareAndSet(false, true)) return;
        states.recoverAll();
        boolean pending=states.cleanup();
        online.start();
        debug.start();
        long interval=Math.min(capacity.limits.waitTimeoutMs(),60_000);
        maintenance.scheduleWithFixedDelay(()->{
            try {
                if(!db.draining())capacity.remind(db);
            } catch(RuntimeException e) {
                LOG.log(System.Logger.Level.WARNING,"暂未完成运行等待超时检查，下个周期重试。");
            }
        },interval,interval,TimeUnit.MILLISECONDS);
        cleanupLater(pending);
    }

    private void cleanupLater(boolean pending) {
        if(closed.get())return;
        maintenance.schedule(() -> {
            boolean more=false;
            try {
                if(!db.draining())more=states.cleanup();
            } catch (RuntimeException e) {
                LOG.log(System.Logger.Level.WARNING, "暂未完成运行保留期清理，下个周期重试。");
            }
            cleanupLater(more);
        },pending?1:300,TimeUnit.SECONDS);
    }

    public void wake() {
        synchronized (db) {
            db.notifyAll();
        }
    }

    public ObjectNode cancel(String run) {
        ObjectNode summary = states.cancel(run);
        Lease lease = active.get(run);
        if (lease != null) lease.cancel();
        return summary;
    }

    public ObjectNode decide(String run, String approval, boolean accepted) {
        return states.decide(run, approval, accepted);
    }

    public ObjectNode releaseEdge(String run, String edge) {
        return states.release(run, edge);
    }

    private void worker(Pool pool) {
        while (!closed.get()) {
            long seen = db.changes();
            EngineTransitions.Claim claim = null;
            try {
                if(!db.draining())claim=states.claim(pool.lane);
            } catch (ApiError e) {
                LOG.log(System.Logger.Level.WARNING, "领取运行暂不可用，错误码 " + e.code);
            }
            if (claim == null) {
                try {
                    db.awaitChange(seen, 1_000);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    return;
                }
                continue;
            }
            String run=claim.run();
            capacity.queued(pool.lane,claim.queueMs());
            long startedAt=System.nanoTime();
            Lease lease = new Lease();
            active.put(run, lease);
            try {
                if (closed.get()) lease.cancel();
                advance(run, lease, pool.parallel);
            } catch (CancellationException ignored) {
                // 显式取消已经提交；关闭服务时保留运行状态，交给下次启动恢复。
            } catch (ApiError e) {
                if (!closed.get() && !"STATE_CONFLICT".equals(e.code)) recoverBeforeRelease(run);
            } catch (RuntimeException unexpected) {
                if (!closed.get()) recoverBeforeRelease(run);
            } finally {
                // 审批或断点放行后另一 worker 可能已接手同一运行。
                active.remove(run, lease);
                capacity.executed(pool.lane,startedAt);
            }
        }
    }

    private void recoverBeforeRelease(String run) {
        while (!closed.get()&&!db.draining()) {
            try {
                states.recover(run);
                return;
            } catch (ApiError e) {
                LOG.log(System.Logger.Level.WARNING, "暂未恢复运行 " + run + "，错误码 " + e.code);
                try {
                    Thread.sleep(250);
                } catch (InterruptedException ex) {
                    Thread.currentThread().interrupt();
                    return;
                }
            }
        }
    }

    private Loaded load(String run) {
        return db.read(c -> {
            ObjectNode row = RunState.head(c, run);
            Map<String, JsonNode> values = new HashMap<>();
            Set<String> completed = new HashSet<>();
            for (JsonNode node : Db.all(c, """
                    SELECT node_id,output_json FROM run_nodes WHERE run_id=? AND status IN ('skipped','succeeded')
                    """, run)) {
                String id = node.path("node_id").asText();
                completed.add(id);
                if (node.hasNonNull("output_json")) values.put(id, J.parse(node.get("output_json").asText()));
            }
            Set<String> taken = new HashSet<>();
            for (JsonNode edge : Db.all(c, "SELECT edge_id FROM taken_edges WHERE run_id=?", run)) {
                taken.add(edge.path("edge_id").asText());
            }
            ObjectNode graph = (ObjectNode) J.parse(row.path("graph_json").asText());
            String workflow = row.path("workflow_id").asText("");
            if (GeneralWorkflows.builtIn(workflow)) graph.put("_builtinWorkflowId",workflow);
            var interrupted = new HashSet<String>();
            for (JsonNode call : Db.all(c, """
                    SELECT m.node_id FROM model_calls m JOIN run_nodes n ON n.run_id=m.run_id AND n.node_id=m.node_id
                    WHERE m.run_id=? AND m.status='unknown' AND n.status='running'
                    """,run)) interrupted.add(call.path("node_id").asText());
            return new Loaded(graph, row.path("input_text").asText(), J.parse(row.path("model_profile_json").asText()),
                    completed, values, taken, interrupted);
        });
    }

    private void advance(String run, Lease lease, ExecutorService parallel) {
        Loaded loaded = load(run);
        if (!trace.dispatch(run, loaded.profile())) {
            cancel(run);
            return;
        }
        List<JsonNode> order = GraphOps.order(loaded.graph());
        Map<String, Integer> ordinals = new HashMap<>();
        for (int i = 0; i < order.size(); i++) ordinals.put(order.get(i).path("id").asText(), i);
        // 升级前排队的运行及已有稳定版也要经过相同检查。
        try {
            GraphOps.checkExternalPaths(loaded.graph(), order);
        } catch (ApiError invalid) {
            failNode(run, invalid.data().path("nodeId").asText(), invalid);
            return;
        }
        for (JsonNode item:order) {
            lease.check();
            String key=item.path("id").asText();
            if(loaded.completed().contains(key)) continue;
            String group=item.path("config").path("parallelGroup").asText("");
            List<JsonNode> wave=new ArrayList<>();
            wave.add(item);
            if(!group.isEmpty() && readyForParallel(item,loaded)) {
                for(JsonNode candidate:order){
                    String id=candidate.path("id").asText();
                    if(!key.equals(id) && !loaded.completed().contains(id) && group.equals(candidate.path("config").path("parallelGroup").asText())
                            && readyForParallel(candidate,loaded)) wave.add(candidate);
                }
            }
            if(wave.size()==1) {
                Result result=process(run,loaded,(ObjectNode)item,ordinals.get(key),lease);
                if(result==null)return;
                accept(loaded,key,result);
            } else {
                var futures=new ArrayList<java.util.concurrent.CompletableFuture<Result>>();
                for(JsonNode n:wave) futures.add(java.util.concurrent.CompletableFuture.supplyAsync(()->{
                    Result result=process(run,loaded,(ObjectNode)n,ordinals.get(n.path("id").asText()),lease);
                    if(result==null)lease.cancel();
                    return result;
                },parallel));
                try { java.util.concurrent.CompletableFuture.allOf(futures.toArray(java.util.concurrent.CompletableFuture[]::new)).join(); }
                catch(java.util.concurrent.CompletionException e) {
                    if(e.getCause() instanceof RuntimeException cause)throw cause;
                    throw e;
                }
                for(int i=0;i<wave.size();i++){
                    Result result=futures.get(i).join();
                    if(result==null)return;
                    accept(loaded,wave.get(i).path("id").asText(),result);
                }
            }
        }
        lease.check();
        ArrayNode outputs = J.arr();
        for (JsonNode node : order) {
            String key = node.path("id").asText();
            if (node.path("type").asText().equals("end") && loaded.values().containsKey(key)) {
                ObjectNode end=J.obj("id",key,"name",node.get("name"),"text",loaded.values().get(key).get("text"));
                if (loaded.values().get(key).has("endValue")) end.set("value",loaded.values().get(key).get("endValue"));
                outputs.add(end);
            }
        }
        try { ReceiptLock.verify(loaded.profile(),loaded.values(),outputs); }
        catch (ApiError conflict) {
            db.tx(c->{RunState.requireRunning(c,run);EngineTransitions.fail(c,run,null,conflict);return null;});
            return;
        }
        finishRun(run, outputs, loaded, order);
    }

    private static void accept(Loaded loaded,String id,Result result){
        loaded.completed().add(id);
        if(result.output()!=null)loaded.values().put(id,result.output());
        loaded.taken().addAll(result.taken());
    }

    private static boolean readyForParallel(JsonNode node,Loaded loaded) {
        String id=node.path("id").asText();
        // 锁定最终答复的步骤串行提交，避免并行分支各自发布同一轮的答复。
        if (ReceiptLock.enabled(loaded.profile(),id)) return false;
        for(JsonNode edge:loaded.graph().path("edges")){
            if(!edge.path("to").asText().equals(id))continue;
            if(edge.has("breakpoint")||!loaded.completed().contains(edge.path("from").asText()))return false;
        }
        return true;
    }

    private Result process(String run,Loaded loaded,ObjectNode node,int ordinal,Lease lease){
        String key=node.path("id").asText();
        boolean attempted=false;
        try (var calls = trace.attach(this::cancel, run, node, loaded.profile())) {
            List<JsonNode> parts = new ArrayList<>();
            for (JsonNode edge : loaded.graph().path("edges")) {
                if (!key.equals(edge.path("to").asText()) || !loaded.taken().contains(edge.path("id").asText())) continue;
                JsonNode source = loaded.values().get(edge.path("from").asText());
                if (source == null) throw EngineTransitions.runtime("INTERNAL_ERROR", "执行路径缺少已完成的上游输出。");
                if (edge.hasNonNull("breakpoint") && GraphOps.breakpointMatches(edge.get("breakpoint"), source)
                        && states.pause(run, edge)) return null;
                parts.add(source);
            }
            if (parts.isEmpty() && !"start".equals(node.path("type").asText())) {
                skip(run, key);
                return new Result(null,List.of());
            }
            GraphOps.Inputs input = GraphOps.inputs(parts, loaded.question(), loaded.profile());
            NodeFields.attachSources(node,loaded.graph(),loaded.values(),loaded.taken(),input.context());
            if ("llm".equals(node.path("type").asText()) && node.path("config").has("agentRole") && loaded.profile().has("conversation"))
                input.context().set("conversation",loaded.profile().get("conversation"));
            GraphOps.recordLimit(input.recorded());
            beginNode(run, key, input.recorded());
            var execution = new NodeExecution(loaded.graph(),node,input.context(),parts,loaded.question(),ordinal,
                    ReceiptLock.current(loaded.profile(),loaded.values()));
            var action = execution.carry(loaded.taken());
            if (action != null) return complete(run,execution,action,null,false);
            String type = node.path("type").asText();
            if ("human".equals(type)) {
                String prompt = GraphOps.expand(GraphOps.field(node,"message"),input.context());
                states.waitForApproval(run,execution,prompt,loaded.values());
                return null;
            }
            if ("api".equals(type)) ApprovalActions.verify(db,execution,loaded.values(),loaded.taken());
            try {
                if ("llm".equals(type)) {
                    if (loaded.interruptedModels().contains(key))
                        throw EngineTransitions.runtime("MODEL_OUTCOME_UNKNOWN","服务重启后无法确认前置模型的回执，已保留原调用记录。");
                    return models.call(run,execution,loaded.profile(),lease);
                }
                attempted=true;
                action = execution.checked(evaluate(run,execution,lease));
            } catch (ApiError error) {
                lease.check();
                // 节点准备失败时也不能用预设结束语替代工作流要求的工具结果。
                if (loaded.profile().path("nodes").path(key).has("toolPolicy")) throw error;
                action = execution.recover(error);
                if (action == null) throw error;
                return complete(run,execution,action,error,attempted);
            }
            return complete(run,execution,action,null,attempted);
        } catch(ApiError e) {
            lease.check();
            if(e.code.equals("STORE_UNAVAILABLE")||e.code.equals("STATE_CONFLICT"))throw e;
            failNode(run,key,e,attempted?node:null);
            return null;
        }
    }

    private Result complete(String run, NodeExecution execution, NodeFallback.Action action, ApiError cause, boolean attempted) {
        return db.tx(c -> {
            RunState.requireRunning(c,run);
            if(attempted)ResourceEvidence.workflow(c,execution.node(),cause);
            return EngineTransitions.complete(c,run,execution,action,cause);
        });
    }

    private GraphOps.Step evaluate(String run, NodeExecution execution, Lease lease) {
        ObjectNode node = execution.node(), input = execution.input();
        String type = node.path("type").asText();
        if (!Set.of("recall","function","api").contains(type)
                && !("knowledge".equals(type) && node.path("config").hasNonNull("libraryId"))) {
            return GraphOps.deterministic(node,input,execution.parts(),execution.ordinal());
        }
        GraphOps.Step step;
        lease.beginExternal();
        try {
            step = switch(type) {
                case "recall" -> knowledge.recall(node,input);
                case "function" -> functions.execute(node,input);
                case "api" -> apis.execute(node,input);
                default -> knowledge.execute(node,input);
            };
        } finally {
            lease.endExternal();
        }
        if ("api".equals(type)) recordWriteReceipt(run,execution.id(),step.output().get("apiCall"));
        lease.check();
        return step;
    }

    /** 独立保留已脱敏的写回执，随后选边或输出限额失败也能核对对端响应。 */
    private void recordWriteReceipt(String run, String node, JsonNode receipt) {
        if (receipt == null || Set.of("GET","HEAD").contains(receipt.path("method").asText())) return;
        ObjectNode recorded = receipt.deepCopy();
        recorded.remove("mapped"); // 映射可能重复引用大字段，成功完成时再写入完整输出。
        db.tx(c -> Db.exec(c, """
            UPDATE run_nodes SET output_json=? WHERE run_id=? AND node_id=? AND output_json IS NULL
            """, J.obj("apiCall",recorded), run, node));
        QualityProbe.pause(db.dir,"api-write-receipt");
    }

    private void beginNode(String run, String node, JsonNode input) {
        db.tx(c -> {
            RunState.requireRunning(c, run);
            int changed = Db.exec(c, """
                    UPDATE run_nodes SET status='running',started_ms=?,input_json=?
                    WHERE run_id=? AND node_id=? AND status='pending'
                    """, Db.now(), J.json(input), run, node);
            if (changed == 1) Db.event(c, run, "node.started", node, null, J.obj());
            return null;
        });
    }

    private void skip(String run, String node) {
        db.tx(c -> {
            RunState.requireRunning(c, run);
            Db.exec(c, "UPDATE run_nodes SET status='skipped',ended_ms=? WHERE run_id=? AND node_id=?", Db.now(), run, node);
            Db.event(c, run, "node.skipped", node, null, J.obj());
            return null;
        });
    }

    private void failNode(String run, String node, ApiError error) {
        failNode(run,node,error,null);
    }

    private void failNode(String run,String node,ApiError error,JsonNode attempted) {
        db.tx(c -> {
            RunState.requireRunning(c, run);
            if(attempted!=null)ResourceEvidence.workflow(c,attempted,error);
            EngineTransitions.fail(c, run, node, error);
            return null;
        });
    }

    private void finishRun(String run, ArrayNode outputs, Loaded loaded, List<JsonNode> order) {
        String payload = J.json(outputs);
        db.tx(c -> {
            RunState.requireRunning(c, run);
            if (payload.getBytes(StandardCharsets.UTF_8).length > GraphOps.OUTPUTS_MAX) {
                EngineTransitions.fail(c, run, null, EngineTransitions.runtime("DATA_LIMIT", "全部结束输出合计超过 512 KiB。"));
            } else if (outputs.isEmpty()) {
                EngineTransitions.fail(c, run, null, EngineTransitions.runtime("NODE_DEAD_END", "没有可达的结束输出。"));
            } else {
                ObjectNode receipt;
                try {
                    receipt = AgentScopes.persist(c, loaded.profile(), order, loaded.values());
                } catch (ApiError error) {
                    EngineTransitions.fail(c, run, null, error);
                    return null;
                }
                Db.exec(c, "UPDATE runs SET status='succeeded',outputs_json=?,terminal_ms=? WHERE id=?", payload, Db.now(), run);
                Db.event(c, run, "run.succeeded", null, null, receipt);
            }
            return null;
        });
    }

    @Override public void close() {
        if (!closed.compareAndSet(false, true)) return;
        active.values().forEach(Lease::cancel);
        wake();
        maintenance.shutdownNow();
        online.workers.shutdown();
        debug.workers.shutdown();
        boolean interrupted = false;
        // 等工作线程结束派发再关闭分支，避免关闭中只提交半组任务。
        for (ExecutorService executor : List.of(maintenance,online.workers,debug.workers,online.parallel,debug.parallel)) {
            executor.shutdown();
            while (!executor.isTerminated()) {
                try {
                    if (!executor.awaitTermination(1, TimeUnit.SECONDS)) wake();
                } catch (InterruptedException e) {
                    interrupted = true;
                }
            }
        }
        if (interrupted) Thread.currentThread().interrupt();
    }
}

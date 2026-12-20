package local.modelui.execution;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.core.RuntimeWindow;
import local.modelui.execution.trace.RunRetention;
import local.modelui.persistence.Db;

/** 使用已提交的运行、受信请求和最后一条事件区分工作类别，重启后不依赖内存计数。 */
public final class RunCapacity {
    public enum Lane {
        ONLINE("online","q.id IS NOT NULL"), DEBUG("debug","q.id IS NULL");
        final String name, filter;
        Lane(String name,String filter) { this.name=name;this.filter=filter; }
    }
    static final String SOURCE=" FROM runs r LEFT JOIN quality_requests q ON q.id=r.id ";
    static final String LAST=" LEFT JOIN run_events e ON e.run_id=r.id AND e.seq=r.last_seq ";
    private static final String OPEN=" WHERE r.status IN ('queued','running','waiting_approval') AND r.terminal_ms IS NULL ";
    static final String WAITING="(r.status='waiting_approval' OR (r.status='running' AND e.kind='edge.breakpoint_hit'))";
    private static final String AGENTS="""
        LEFT JOIN agent_turns t ON t.run_id=r.id
        LEFT JOIN agent_sessions s ON s.id=t.session_id
        """;
    private static final System.Logger LOG=System.getLogger(RunCapacity.class.getName());
    private final long sinceMs=Db.now();
    private final Metrics online=new Metrics(),debug=new Metrics();
    private final Set<String> warned=new HashSet<>();

    public RunLimits limits() { return limits; }

    final RunLimits limits=RunLimits.load(System.getenv());

    private Metrics metrics(Lane lane) { return lane==Lane.ONLINE?online:debug; }

    // 仅在同一写事务内、幂等回执检查后执行。放行不重新争抢受理名额，按再次入队时间排队。
    public void admit(Connection c,Lane lane,String agent) throws SQLException {
        // 默认可运行阈值与单类上限相同，受理时无需读取任何事件。
        boolean separate=limits.active()<limits.lane();
        String paused=separate?"sum(CASE WHEN "+lane.filter+" AND "+WAITING+" THEN 1 ELSE 0 END)":"0";
        var row=Db.one(c,"SELECT count(*) AS n,sum(CASE WHEN "+lane.filter+" THEN 1 ELSE 0 END) AS owned,"+
                paused+" AS paused"+SOURCE+(separate?LAST:"")+OPEN);
        int owned=row.path("owned").asInt();
        if(owned>=limits.lane())throw reject(lane,agent,"lane_limit","该类未结束运行已达上限。");
        if(row.path("n").asInt()>=limits.total())throw reject(lane,agent,"total_limit","未结束运行总数已达上限。");
        if(owned-row.path("paused").asInt()>=limits.active())
            throw reject(lane,agent,"active_limit","该类可执行运行已达受理上限。");
    }

    // 在任何外部调用前为可能挂起的图预留位置。按整张冻结图计一次，多个断点或审批不重复占位。
    public void reserveWait(Connection c,Lane lane,String agent,JsonNode graph) throws SQLException {
        int limit=lane==Lane.ONLINE?limits.onlineSuspended():limits.suspended();
        if(limit==limits.lane()&&(lane==Lane.DEBUG||limits.agentSuspended()==limit))return;
        boolean mayWait=false;
        for(var node:graph.path("nodes"))if("human".equals(node.path("type").asText()))mayWait=true;
        for(var edge:graph.path("edges"))if(edge.hasNonNull("breakpoint"))mayWait=true;
        if(!mayWait)return;
        String breakpoint=Db.mysql(c)
                ?"JSON_CONTAINS_PATH(r.graph_json,'one','$.edges[*].breakpoint')"
                :"EXISTS (SELECT 1 FROM json_each(r.graph_json,'$.edges') WHERE json_type(value,'$.breakpoint') IS NOT NULL)";
        var row=Db.one(c,"SELECT count(*) AS n,count(CASE WHEN q.agent_id=? THEN 1 END) AS per_agent"+SOURCE+OPEN+" AND "+lane.filter+
                " AND (EXISTS (SELECT 1 FROM run_nodes n WHERE n.run_id=r.id AND n.node_type='human') OR "+breakpoint+")",agent);
        if(row.path("n").asInt()>=limit)
            throw reject(lane,agent,"suspended_limit","该类人工审批和断点预留名额已满。");
        if(lane==Lane.ONLINE&&row.path("per_agent").asInt()>=limits.agentSuspended())
            throw reject(lane,agent,"agent_suspended_limit","该 Agent 的审批和断点预留名额已满，请先处理待办。");
    }

    private ApiError reject(Lane lane,String agent,String reason,String message) {
        metrics(lane).reject(agent,reason);
        return new ApiError(429,"RUN_CAPACITY",message+"请稍后重试。")
                .detail("lane",J.tree(lane.name)).detail("reason",J.tree(reason));
    }

    void queued(Lane lane,long ms) { metrics(lane).queue.add(ms); }
    void executed(Lane lane,long startedAt) { metrics(lane).execution.since(startedAt); }

    /** 只提醒，不在事件尾部追加记录，避免改变以最后一条事件标识的断点或审批。 */
    void remind(Db db) {
        long cutoff=Db.now()-limits.waitTimeoutMs();
        var rows=db.read(c->Db.all(c,"SELECT r.id,r.last_seq,r.status,coalesce(q.agent_id,s.agent_id) AS agent"+
                SOURCE+LAST+AGENTS+OPEN+" AND "+WAITING+" AND r.updated_ms<=?",cutoff));
        Set<String> current=new HashSet<>();
        for(var row:rows) {
            String id=row.path("id").asText(),key=id+"/"+row.path("last_seq").asText();
            current.add(key);
            if(warned.add(key))LOG.log(System.Logger.Level.WARNING,"RUN_WAIT_OVERDUE "+
                    ("waiting_approval".equals(row.path("status").asText())?"approval":"breakpoint")+
                    " run="+id+" agent="+row.path("agent").asText("-")+"，请人工处理。");
        }
        warned.retainAll(current);
    }

    ObjectNode snapshot(Connection c, RunRetention retention) throws SQLException {
        long now=Db.now();
        Depth currentOnline=new Depth(),currentDebug=new Depth();
        for(var row:Db.all(c,"SELECT r.id,r.status,r.queued_ms,r.updated_ms,e.kind,q.id AS online_id,"+
                "coalesce(q.agent_id,s.agent_id) AS agent"+SOURCE+LAST+AGENTS+OPEN+" ORDER BY r.updated_ms,r.id")) {
            var depth=row.hasNonNull("online_id")?currentOnline:currentDebug;
            depth.add(row,now,limits.waitTimeoutMs());
        }
        var background=J.obj("review",backlog(c,"inspections","queued","'checking'"),
                "replay",backlog(c,"batches","queued","'running'"),
                "repair",backlog(c,"repairs","queued","'attributing','building'"),
                "archive",backlog(c,"jobs","ready","'leased'"));
        return J.obj("total",currentOnline.total+currentDebug.total,"sinceMs",sinceMs,"limits",limits,"retention",retention.summary(c),
                "online",currentOnline.summary(online),"debug",currentDebug.summary(debug),"background",background);
    }

    private static ObjectNode backlog(Connection c,String table,String ready,String busy) throws SQLException {
        var row=Db.one(c,"SELECT count(*) AS n,count(CASE WHEN state=? THEN 1 END) AS queued,"+
                "min(CASE WHEN state=? THEN updated_ms END) AS oldest FROM quality_"+table+
                " WHERE state IN (?,"+busy+")",ready,ready,ready);
        long count=row.path("n").asLong(),queued=row.path("queued").asLong();
        return J.obj("total",count,"queued",queued,"running",count-queued,
                "oldestQueuedMs",queued==0?0:Math.max(0,Db.now()-row.path("oldest").asLong()));
    }

    private static final class Depth {
        final Map<String,ObjectNode> agents=new LinkedHashMap<>();
        final com.fasterxml.jackson.databind.node.ArrayNode overdueRuns=J.arr();
        int total,queued,running,approvals,breakpoints;
        long oldestQueued,oldestWaiting;
        void add(JsonNode row,long now,long timeout) {
            total++;
            String agent=row.path("agent").asText(null);
            var counts=agents.computeIfAbsent(agent,key->J.obj("agentId",key,"total",0,"queued",0,
                    "running",0,"approvals",0,"breakpoints",0,"overdue",0));
            increment(counts,"total");
            String status=row.path("status").asText();
            if("queued".equals(status)) {
                queued++;
                increment(counts,"queued");
                oldestQueued=Math.max(oldestQueued,now-row.path("queued_ms").asLong());
            } else if("waiting_approval".equals(status)||"edge.breakpoint_hit".equals(row.path("kind").asText())) {
                boolean approval="waiting_approval".equals(status);
                if(approval)approvals++;else breakpoints++;
                increment(counts,approval?"approvals":"breakpoints");
                long age=now-row.path("updated_ms").asLong();
                oldestWaiting=Math.max(oldestWaiting,age);
                if(age>=timeout) {
                    increment(counts,"overdue");
                    overdueRuns.add(J.obj("runId",row.get("id"),"agentId",agent,"waitingMs",age,
                            "kind",approval?"approval":"breakpoint"));
                }
            } else {
                running++;
                increment(counts,"running");
            }
        }
        private static void increment(ObjectNode counts,String field) { counts.put(field,counts.path(field).asInt()+1); }
        ObjectNode summary(Metrics metrics) {
            var result=metrics.snapshot();
            result.put("total",total).put("queued",queued).put("running",running).put("approvals",approvals)
                    .put("breakpoints",breakpoints).put("suspended",approvals+breakpoints)
                    .put("oldestQueuedMs",oldestQueued).put("oldestWaitingMs",oldestWaiting).put("overdue",overdueRuns.size());
            result.set("overdueRuns",overdueRuns);
            result.set("agents",J.tree(agents.values()));
            return result;
        }
    }

    private static final class Metrics {
        // 一次领取为一段，人工等待不计入执行时间。
        final RuntimeWindow queue=new RuntimeWindow(),execution=new RuntimeWindow();
        private final Map<String,Long> reasons=new LinkedHashMap<>();
        private long rejected;
        private ObjectNode lastRejected;
        synchronized void reject(String agent,String reason) {
            rejected++;
            reasons.merge(reason,1L,Long::sum);
            lastRejected=J.obj("atMs",Db.now(),"reason",reason,"agentId",agent);
        }
        synchronized ObjectNode snapshot() {
            return J.obj("rejected",rejected,"rejectionReasons",reasons,"lastRejected",lastRejected==null?null:lastRejected.deepCopy(),
                    "queueMs",queue.summary(),"executionMs",execution.summary());
        }
    }
}

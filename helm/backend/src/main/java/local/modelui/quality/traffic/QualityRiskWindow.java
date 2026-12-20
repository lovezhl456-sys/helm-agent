package local.modelui.quality.traffic;

import com.fasterxml.jackson.databind.JsonNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import local.modelui.core.Checks;
import local.modelui.persistence.Db;
import local.modelui.quality.data.EvidenceChanges;
import local.modelui.quality.data.PolicySnapshots;
import local.modelui.quality.data.QualityPopulation;
import local.modelui.quality.data.QualityPromotion;
import local.modelui.quality.traffic.QualityStageEvidence.Scope;

import static local.modelui.quality.data.QualityData.text;
import static local.modelui.quality.data.QualityStore.get;

/** 只为已启用指标风险的阶段预读。报告、提审、批准仍始终读取本事务内完整证据。 */
public final class QualityRiskWindow {
    // 同一服务只有一个写入者。登记后直到替换快照，写过的请求都回表，事务回滚最多多读证据。
    private static final int MAX_WINDOWS=4,REFRESH_AT=64,MAX_CHANGED=256,MAX_ROWS=20000;
    private static final long MAX_WEIGHT=16L*1024*1024;
    private static final Map<Scope,Window> windows=new LinkedHashMap<>();
    private static final class Window {
        final String database;
        final EvidenceChanges changes;
        QualityStageEvidence base;

        Window(String database, String agent) {
            this.database = database;
            this.changes = EvidenceChanges.watch(agent, MAX_CHANGED);
        }
    }

    static Scope scope(JsonNode request){
        var assignment=request.path("assignment");
        boolean baseline=assignment.hasNonNull(QualityPromotion.STABLE);
        boolean monitored=baseline||QualityRouting.monitor(assignment);
        if(!QualityPopulation.eligible(request)||!"B".equals(text(assignment,"arm"))&&!monitored)return null;
        String exp=text(assignment,baseline?QualityPromotion.STABLE:"experimentId");
        String stage=text(assignment,baseline?QualityPromotion.STAGE:"stageId");
        return exp.isEmpty()||stage.isEmpty()?null:new Scope(text(request,"agentId"),exp,stage,monitored);
    }
    private static synchronized boolean needsRefresh(Scope scope) {
        var window = windows.get(scope);
        return window == null || window.changes.needsRefresh(REFRESH_AT);
    }

    private static synchronized Window watch(Scope scope, String database) {
        // 超限标记已停止跟踪，先移除对应快照，再按原登记顺序淘汰。
        windows.values().removeIf(window -> !window.changes.active());
        var previous = windows.get(scope);
        if (previous != null) {
            previous.changes.close();
        } else if (windows.size() >= MAX_WINDOWS) {
            windows.remove(windows.keySet().iterator().next()).changes.close();
        }
        var window = new Window(database, scope.agent());
        windows.put(scope, window);
        return window;
    }

    private static synchronized void publish(Scope scope, Window window, QualityStageEvidence data) {
        if (windows.get(scope) != window) return;
        if (data == null || !window.changes.active()) {
            windows.remove(scope);
            window.changes.close();
        } else {
            window.base = data;
        }
    }

    private static boolean fits(QualityStageEvidence data){
        long size=0;
        for(var row:data.rows.values()){
            size+=512L+2L*(row.run.length()+row.arm.length()+row.release.length()+row.session.length()+row.user.length()+row.status.length());
            for(var id:row.passed)size+=128L+2L*id.length();
            for(var f:row.findings)size+=128L+2L*(f.item().length()+f.status().length());
            for(var o:row.outcomes)size+=192L+2L*(o.id().length()+o.action().length()+o.status().length());
            if(size>MAX_WEIGHT)return false;
        }
        return true;
    }
    public static void prepare(Db db,JsonNode turns){
        var targets=new LinkedHashSet<Scope>();
        for(var row:turns){
            var key=scope(Checks.decoded(row,"doc"));
            if(key!=null&&needsRefresh(key))targets.add(key);
        }
        for(var key:targets){
            boolean enabled=db.read(c->{
                var policy=PolicySnapshots.get(c,key.agent());
                for(var rule:policy.path("riskRules"))if("metric".equals(text(rule,"evidenceType"))){
                    var exp=get(c,"experiments",key.experiment());
                    return exp!=null&&key.stage().equals(text(exp,"currentStageId"))&&Set.of("active","completed").contains(text(exp,"status"));
                }
                return false;
            });
            if(!enabled)continue;
            // 通过现有写锁与先前事务同步。此处只登记失效监听，扫描与解码在新的只读事务进行。
            var window=db.tx(c->watch(key,c.getMetaData().getURL()));
            QualityStageEvidence result=null;
            try{
                var data=db.read(c->{
                    String stage=Db.mysql(c)?"stage_id":"json_extract(doc,'$.stageId')";
                    long n=Db.one(c,"SELECT COUNT(*) AS n FROM quality_exposures WHERE parent_id=? AND "+stage+"=?",
                            key.experiment(),key.stage()).path("n").asLong();
                    if(key.promoted())n+=Db.one(c,"SELECT COUNT(*) AS n FROM quality_exposures WHERE agent_id=? "
                            +"AND json_extract(doc,'$.stablePromotionExperimentId')=? AND json_extract(doc,'$.stablePromotionStageId')=?",
                            key.agent(),key.experiment(),key.stage()).path("n").asLong();
                    if(n>MAX_ROWS)return null;
                    return QualityStageEvidence.load(c,key,Long.MIN_VALUE,Long.MAX_VALUE,true,true,false,null);
                });
                if(data!=null&&fits(data))result=data;
            }finally{
                publish(key,window,result);
            }
        }
    }
    static QualityStageEvidence read(Connection c,Scope scope,long from,long to,boolean items,boolean business)throws SQLException{
        QualityStageEvidence base=null;
        Set<String> changes=null;
        String database=c.getMetaData().getURL();
        synchronized(QualityRiskWindow.class){
            var w=windows.get(scope);
            if (w != null && w.base != null && Objects.equals(w.database, database)) {
                changes = w.changes.snapshot();
                if (changes != null) base = w.base;
                else windows.remove(scope);
            }
        }
        if(base==null)return QualityStageEvidence.load(c,scope,from,to,items,business,false,null);
        if(changes.isEmpty())return base;
        // 增量只属于本事务，禁止将未提交结果写回快照。替换时同时移除已不再符合条件的旧请求。
        var current=QualityStageEvidence.load(c,scope,from,to,items,business,false,changes);
        for(var entry:base.rows.entrySet())if(!changes.contains(entry.getKey()))current.rows.put(entry.getKey(),entry.getValue());
        return current;
    }
}

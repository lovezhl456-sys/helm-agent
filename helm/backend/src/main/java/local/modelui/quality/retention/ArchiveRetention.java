package local.modelui.quality.retention;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import local.modelui.core.HistoryPolicy;
import local.modelui.core.J;
import local.modelui.execution.trace.RunRetention;
import local.modelui.persistence.Db;

/** 运行快照与原文同时到期。保留操作号、身份摘要、节点路径和审批索引，禁止用空白原文重新评测。 */
public final class ArchiveRetention implements RunRetention {
    static final int BATCH_SIZE = 100;
    private static final String DUE=" FROM runs WHERE terminal_ms IS NOT NULL AND terminal_ms<=?";

    static String marks(int count){
        return String.join(",",Collections.nCopies(count,"?"));
    }

    public static boolean expiredBatch(Connection c,String batch)throws SQLException{
        return Db.one(c,"SELECT 1 AS hit FROM quality_cases WHERE parent_id=? AND json_extract(doc,'$.contentExpired') IS NOT NULL LIMIT 1",batch)!=null;
    }


    // 一批仅更新对应的 JSON 副本。修订同步递增使两种检索的缓存失效，业务发生时间保持不变。
    static void redact(Connection c,String table,String key,List<String> ids,long now,String... fields)throws SQLException{
        if(ids.isEmpty())return;
        String paths=String.join(",",Arrays.stream(fields).map(f->"'$."+f+"'").toList());
        String truth=Db.mysql(c)?"CAST('true' AS JSON)":"json('true')";
        String mask=table.equals("calls")?",'$.reusable',"+(Db.mysql(c)?"CAST('false' AS JSON)":"json('false')"):"";
        String sql="UPDATE quality_"+table+" SET doc=json_set(json_remove(doc,"+paths+"),'$.contentExpired',"+truth+
                ",'$.expiredAtMs',?,'$.revision',revision+1"+mask+"),revision=revision+1 WHERE "+key+
                " IN ("+marks(ids.size())+") AND json_extract(doc,'$.contentExpired') IS NULL";
        List<Object> args=new ArrayList<>();args.add(now);args.addAll(ids);
        Db.exec(c,sql,args.toArray());
    }

    private static void retire(Connection c,List<String> ids,long now)throws SQLException{
        if(ids.isEmpty())return;
        redact(c,"requests","id",ids,now,"input","message","conversation","outputs","error","sessionSnapshot","variables");
        redact(c,"steps","parent_id",ids,now,"input","output","error");
        redact(c,"calls","parent_id",ids,now,"input","result","error","inputRef","responseRef");
        InspectionRetention.expireEvidence(c,ids,now);
        OutcomeRetention.expireEvidence(c,ids,now);
        String original=Db.mysql(c)?"original_run_id":"json_extract(doc,'$.originalRunId')";
        var sides=new ArrayList<String>();
        for(var row:Db.all(c,"SELECT id FROM quality_cases WHERE "+original+" IN ("+marks(ids.size())+")",ids.toArray()))
            sides.add(row.path("id").asText());
        for(int i=0;i<sides.size();i+=BATCH_SIZE){
            var part=sides.subList(i,Math.min(sides.size(),i+BATCH_SIZE));
            redact(c,"decisions","parent_id",part,now,"input","historicalInput","result","error","toolEvidence","simulationReceipt");
            redact(c,"cases","id",part,now,"input","outputs","steps","error","evaluationReceipt","evaluationError","scoreIssues","scores","originalOutcomes");
        }
    }

    // 兼顾旧版已删运行、质量台账仍留原文的请求。
    private static String orphan(Connection c){
        String end=Db.mysql(c)?"q.terminal_ms":"json_extract(q.doc,'$.terminalMs')";
        return " FROM quality_requests q WHERE q.state IN ('succeeded','failed','cancelled') AND q.created_ms<=?"+
                " AND coalesce("+end+",q.updated_ms)<=? AND json_extract(q.doc,'$.contentExpired') IS NULL"+
                " AND NOT EXISTS(SELECT 1 FROM runs r WHERE r.id=q.id)";
    }

    @Override
    public boolean batch(Connection c) throws SQLException {
        long now=Db.now(),cutoff=now-HistoryPolicy.WINDOW_MS;
        var expired=new ArrayList<String>();
        for(var row:Db.all(c,"SELECT id"+DUE+" ORDER BY terminal_ms,id LIMIT "+BATCH_SIZE,cutoff))
            expired.add(row.path("id").asText());
        if(!expired.isEmpty()){
            String filter=" IN ("+marks(expired.size())+")";
            // 调试运行没有质量副本。避免为此类数据反复扫描回归样本。
            var online=new ArrayList<String>();
            for(var r:Db.all(c,"SELECT id FROM quality_requests WHERE id"+filter,expired.toArray()))online.add(r.path("id").asText());
            retire(c,online,now);
            Db.exec(c,"INSERT INTO agent_expired_turns(id,session_id) SELECT id,session_id FROM agent_turns WHERE run_id"+filter,expired.toArray());
            Db.exec(c,"DELETE FROM runs WHERE id"+filter,expired.toArray());
        }
        if(expired.size()==BATCH_SIZE)return true;
        var legacy=new ArrayList<String>();
        for(var r:Db.all(c,"SELECT q.id"+orphan(c)+" LIMIT "+BATCH_SIZE,cutoff,cutoff))legacy.add(r.path("id").asText());
        retire(c,legacy,now);
        boolean moreEvents=OutcomeRetention.expireUnmatched(c,now);
        boolean moreReviews=InspectionRetention.expireLegacy(c,now);
        if(Db.mysql(c)||Db.one(c,"SELECT 1 FROM sqlite_schema WHERE type='table' AND name='team_audit'")!=null)
            Db.exec(c,"UPDATE team_audit SET reason='请求业务补查' WHERE created_ms<=? AND reason<>'请求业务补查' "+
                    "AND object_id LIKE '/api/model-ui/v1/quality/outcomes/%/queries'",cutoff);
        return moreEvents||moreReviews||legacy.size()==BATCH_SIZE;
    }

    @Override
    public ObjectNode summary(Connection c) throws SQLException {
        long now=Db.now(),cutoff=now-HistoryPolicy.WINDOW_MS;
        var live=Db.one(c,"SELECT count(*) AS n,min(terminal_ms) AS oldest"+DUE,cutoff);
        var legacy=Db.one(c,"SELECT count(*) AS n,min(coalesce(json_extract(q.doc,'$.terminalMs'),q.updated_ms)) AS oldest"+orphan(c),cutoff,cutoff);
        long oldest=Math.min(live.path("oldest").asLong(now),legacy.path("oldest").asLong(now));
        return J.obj("days",HistoryPolicy.WINDOW_MS/86_400_000,"pending",live.path("n").asLong()+legacy.path("n").asLong(),
                "oldestOverdueMs",Math.max(0,cutoff-oldest));
    }
}

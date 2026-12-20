package local.modelui.logs;

import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import local.modelui.access.TeamAccess;
import local.modelui.access.TeamEvidence;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.logs.RequestTerms.Ref;
import local.modelui.logs.RequestTerms.Source;
import local.modelui.persistence.Db;
import local.modelui.persistence.SqlQuery;

/** 分来源取有序编号，合并后才加载最终页的诊断信息，避免每批重建全部来源的大文档联合查询。 */
final class MySqlRequestPage {
    private static final int BATCH=256;
    private static final String RECORDS="""
        WITH records(id,created_ms,terminal_ms,name,status,workflow_id,workflow_revision,agent_id,
            source,release_id,question,answer,error,archived,batch_id,original_id,locator,modified,sequence_number,evidence_revision) AS (
        """;
    private static final String KEYS="""
        ) SELECT r.id,r.created_ms,r.locator,r.modified,r.sequence_number,r.evidence_revision,r.terminal_ms
          FROM records r WHERE 1=1
        """;
    // 全局检索不拉取 Agent 会话和请求文档。已结算运行及其调用在同一终态事务冻结。
    private static final String LIVE_KEYS="""
        SELECT r.id,r.created_ms,r.id,r.updated_ms,r.last_seq,0,r.terminal_ms FROM runs r WHERE 1=1
        """;
    // 先在两个窄索引上找已清理的编号，再按这些编号取归档。LIMIT 阻止优化器把文档读取下推到全量反连接。
    private static final String ARCHIVED_KEYS="""
        SELECT q.id,coalesce(q.accepted_ms,q.created_ms),
               CASE WHEN q.state IN ('failed','succeeded','cancelled') THEN q.updated_ms END,NULL,q.state,json_extract(q.doc,'$.workflowId'),
               json_extract(q.doc,'$.workflowRevision'),q.agent_id,'online',q.release_id,NULL,NULL,NULL,1,NULL,NULL,
               q.id,q.updated_ms,0,q.revision
        """;
    // 索引的版本号不能充当运行事件序号。只有实际运行快照才有 updated_ms 与 last_seq。
    private static final String DETAILS="""
        ) SELECT r.id,r.created_ms,r.terminal_ms,r.name,r.status,r.workflow_id,r.workflow_revision,
                 r.agent_id,r.source,r.release_id,r.question,r.archived,r.batch_id,r.original_id,r.locator,
                 w.deleted_ms AS workflow_deleted_ms,w.name AS current_name,
                 CASE WHEN r.batch_id IS NULL THEN r.modified END AS updated_ms,
                 CASE WHEN r.batch_id IS NULL THEN r.sequence_number END AS last_seq,NULL AS matched_at
        """;
    private static final String WORKFLOW=" FROM records r LEFT JOIN workflows w ON w.id=r.workflow_id ";
    private static final String NO_SNAPSHOT="""
        FROM (SELECT h.id FROM quality_requests h FORCE INDEX (uq_id) LEFT JOIN runs u ON h.id=u.id
              WHERE u.id IS NULL LIMIT 18446744073709551615) archived_ids
        JOIN quality_requests q ON q.id=archived_ids.id
        """;
    private final Connection connection;
    private final Map<String,String> query;
    private final int limit;
    private final RequestTerms terms;
    private final MySqlLogSearch search;
    private final List<ObjectNode> selected=new ArrayList<>();
    private final Map<String,ObjectNode> workflows=new HashMap<>(),releases=new HashMap<>();

    MySqlRequestPage(Connection c,Map<String,String> q,String term,int limit)throws SQLException{
        connection=c;query=q;this.limit=limit;
        terms=new RequestTerms(c,term);
        terms.currentNames(c,Checks.optionalId(q,"workflowId"));
        search=term.isEmpty()?null:new MySqlLogSearch(c,term);
    }
    ArrayNode read()throws SQLException{
        String wanted=query.get("source");
        if(!"replay".equals(wanted))collect(Source.LIVE);
        boolean exact=query.containsKey("runId");
        if((!exact||selected.isEmpty())&&(wanted==null||wanted.equals("online")))collect(Source.ARCHIVE);
        if((!exact||selected.isEmpty())&&(wanted==null||wanted.equals("replay")))collect(Source.REPLAY);
        selected.sort(Comparator.comparingLong((ObjectNode r)->r.path("created_ms").asLong())
                .thenComparing(r->r.path("id").asText()).reversed());
        var rows=J.arr();
        Map<String,ObjectNode> runs=new HashMap<>();
        for(var row:selected){
            if(rows.size()==limit)break;
            rows.add(row);
            if(!row.hasNonNull("batch_id")&&!row.path("archived").asBoolean())runs.put(row.path("id").asText(),row);
        }
        if(!runs.isEmpty()){
            String ids=String.join(",",Collections.nCopies(runs.size(),"?"));
            for(var head:Db.all(connection,"SELECT r.id,"+RequestIndex.diagnostics()+", (SELECT count(*) FROM run_nodes n "
                    +"WHERE n.run_id=r.id AND "+Logs.VISITED+") AS visited FROM runs r WHERE r.id IN ("+ids+")",runs.keySet().toArray()))
                runs.get(head.path("id").asText()).setAll((ObjectNode)head);
        }
        terms.report("logs");
        return rows;
    }
    // 已有投影列与归档文档在同一事务生成。筛选与详情遵循相同的取值规则。
    private static String sql(Source source){
        return switch(source){
            case LIVE->RequestIndex.live(true);
            case ARCHIVE->ARCHIVED_KEYS+" FROM quality_requests q WHERE NOT EXISTS(SELECT 1 FROM runs u WHERE u.id=q.id)";
            case REPLAY->RequestIndex.replay(true);
            default->throw new IllegalArgumentException();
        };
    }
    private void collect(Source source)throws SQLException{
        String base=RECORDS+sql(source);
        String metadata=base+KEYS;
        if(source==Source.LIVE&&TeamAccess.current()==null&&!query.containsKey("agentId")&&!query.containsKey("source"))metadata=LIVE_KEYS;
        if(source==Source.ARCHIVE&&!query.containsKey("runId"))metadata=RECORDS+ARCHIVED_KEYS+NO_SNAPSHOT+KEYS;
        var where=new SqlQuery(metadata);
        RequestIndex.filters(where,query,source!=Source.REPLAY,source==Source.REPLAY);
        int start=selected.size();
        int window=search==null?(TeamAccess.current()==null?limit:BATCH):source==Source.ARCHIVE?120_000:16_384;
        String last=null;long time=0;
        while(selected.size()-start<limit){
            var keys=new SqlQuery(where.sql());
            keys.bind(where.parameters());
            if(last!=null)keys.add(" AND (r.created_ms<? OR (r.created_ms=? AND r.id<?))",time,time,last);
            keys.add(" ORDER BY r.created_ms DESC,r.id DESC LIMIT ?",window);
            var refs=new ArrayList<Ref>();
            int checked=0;
            try(var ps=Db.statement(connection,keys.sql(),keys.parameters())){
                ps.setFetchSize(Integer.MIN_VALUE);
                try(var rows=ps.executeQuery()){
                    while(rows.next()){
                        last=rows.getString(1);time=rows.getLong(2);checked++;
                        var ref=new Ref(rows.getString(3),rows.getLong(4),rows.getLong(5),source==Source.LIVE?0:rows.getLong(6),rows.getObject(7)!=null);
                        if(terms.candidate(source,ref))refs.add(ref);
                    }
                }
            }
            for(int i=0;i<refs.size();i+=BATCH){
                var batch=refs.subList(i,Math.min(i+BATCH,refs.size()));
                var rows=details(base,source,batch);
                for(var row:rows){
                    if(search!=null&&!row.hasNonNull("matched_at"))continue;
                    selected.add((ObjectNode)row);
                    if(selected.size()-start>=limit)return;
                }
            }
            if(checked<window)break;
        }
    }
    // 多条归档通常来自同一个版本。每批只读一次发布名称，每份归档文档也只解析一次。
    private void names(Map<String,ObjectNode> cache,Set<String> ids,String sql)throws SQLException{
        if(cache.size()>2048)cache.clear();
        ids.removeAll(cache.keySet());
        if(ids.isEmpty())return;
        String marks=String.join(",",Collections.nCopies(ids.size(),"?"));
        for(var row:Db.all(connection,sql+" WHERE id IN ("+marks+")",ids.toArray()))
            cache.put(row.path("id").asText(),(ObjectNode)row);
    }
    private ArrayNode archived(Set<String> ids,String marks)throws SQLException{
        var byId=new HashMap<String,ObjectNode>();
        var flows=new HashSet<String>();var versions=new HashSet<String>();
        try(var ps=Db.statement(connection,"SELECT id,state,created_ms,doc,agent_id FROM quality_requests WHERE id IN ("+marks+")",ids.toArray())){
            ps.setFetchSize(Integer.MIN_VALUE);
            try(var raw=ps.executeQuery()){
                while(raw.next()){
                    var d=J.parse(raw.getString(4));
                    String id=raw.getString(1);
                    String wf=d.path("workflowId").asText(null),release=d.path("releaseId").asText(null);
                    if(wf!=null)flows.add(wf);
                    if(release!=null)versions.add(release);
                    var row=J.obj("id",id,"locator",id,"created_ms",d.path("acceptedMs").asLong(raw.getLong(3)),
                            "terminal_ms",d.get("terminalMs"),"status",raw.getString(2),"workflow_id",wf,
                            "workflow_revision",d.get("workflowRevision"),"agent_id",raw.getString(5),
                            "source","online","release_id",release,"question",d.get("input"),"archived",true);
                    if(search!=null){row.set("answer",d.get("outputs"));row.set("error",d.get("error"));}
                    byId.put(id,row);
                }
            }
        }
        names(workflows,flows,"SELECT id,name,deleted_ms FROM workflows");
        names(releases,versions,"SELECT id,json_extract(doc,'$.graph.name') AS name FROM quality_releases");
        var rows=J.arr();
        for(String id:ids){
            var row=byId.get(id);
            var flow=workflows.get(row.path("workflow_id").asText());
            if(flow!=null){row.set("current_name",flow.get("name"));row.set("workflow_deleted_ms",flow.get("deleted_ms"));}
            var release=releases.get(row.path("release_id").asText());
            row.put("name",release==null?"已归档请求":release.path("name").asText("已归档请求"));
            rows.add(row);
        }
        return rows;
    }
    private ArrayNode details(String base,Source source,List<Ref> batch)throws SQLException{
        String column=switch(source){
            case LIVE->" WHERE r.id";
            case ARCHIVE->" AND q.id";
            case REPLAY->" AND x.id";
            default->throw new IllegalArgumentException();
        };
        var index=new LinkedHashMap<String,Ref>();
        for(var ref:batch)index.put(ref.id(),ref);
        String args=String.join(",",Collections.nCopies(index.size(),"?"));
        String fields=DETAILS+(search==null?"":",r.answer,r.error")+WORKFLOW;
        var rows=source==Source.ARCHIVE?archived(index.keySet(),args):
                Db.all(connection,base+column+" IN ("+args+")"+fields+" ORDER BY r.created_ms DESC,r.id DESC",index.keySet().toArray());
        TeamEvidence.restrict(connection,rows);
        if(search!=null)search.markRequests(rows,terms,source,index);
        else terms.loaded(rows.size());
        for(var row:rows)((ObjectNode)row).remove(List.of("answer","error","current_name"));
        return rows;
    }
}

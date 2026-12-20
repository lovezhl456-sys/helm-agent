package local.modelui.logs;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import local.modelui.access.QualityEvidencePolicy;
import local.modelui.access.TeamAccess;
import local.modelui.access.TeamEvidence;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import local.modelui.persistence.SqlQuery;
import org.sqlite.Function;

import static local.modelui.core.Checks.cursor;
import static local.modelui.core.Checks.id;
import static local.modelui.core.Checks.keyword;
import static local.modelui.core.Checks.known;
import static local.modelui.core.Checks.limit;
import static local.modelui.core.Checks.number;
import static local.modelui.core.Checks.optionalId;
import static local.modelui.core.Checks.position;
import static local.modelui.core.Checks.uuid;

/** 请求、留存线上证据和双侧回归的统一目录。列表只投影本页摘要，原始内容不进入游标。 */
final class RequestIndex {
    private RequestIndex() {}

    // 每条线上请求只有一个编号。清理运行快照后，质量归档才接替该行。
    static String live(boolean mysql){return """
          SELECT r.id, r.created_ms, r.terminal_ms, r.name, r.status, r.workflow_id, r.workflow_revision,
                 COALESCE(q.agent_id,s.agent_id) AS agent_id,
                 CASE WHEN q.id IS NULL THEN 'debug' ELSE 'online' END AS source,
                 %s AS release_id, r.input_text AS question,
                 r.outputs_json AS answer, r.error_json AS error, 0 AS archived,
                 NULL AS batch_id, NULL AS original_id, r.id AS locator, r.updated_ms AS modified,
                 r.last_seq AS sequence_number,q.revision AS evidence_revision
          FROM runs r LEFT JOIN quality_requests q ON q.id=r.id
          LEFT JOIN agent_turns t ON t.run_id=r.id LEFT JOIN agent_sessions s ON s.id=t.session_id
        """.formatted(mysql?"q.release_id":"json_extract(q.doc,'$.releaseId')");}
    private static final String ARCHIVED = """
          SELECT q.id,coalesce(json_extract(q.doc,'$.acceptedMs'),q.created_ms),json_extract(q.doc,'$.terminalMs'),
                 coalesce(json_extract(l.doc,'$.graph.name'),'已归档请求'),q.state,json_extract(q.doc,'$.workflowId'),
                 json_extract(q.doc,'$.workflowRevision'),q.agent_id,'online',l.id,json_extract(q.doc,'$.input'),
                 json_extract(q.doc,'$.outputs'),json_extract(q.doc,'$.error'),1,NULL,NULL,q.id,q.updated_ms,0,q.revision
          FROM quality_requests q LEFT JOIN quality_releases l ON l.id=json_extract(q.doc,'$.releaseId')
          WHERE NOT EXISTS(SELECT 1 FROM runs u WHERE u.id=q.id)
        """;
    static String replay(boolean mysql){return """
          SELECT %s,x.created_ms,
                 CASE WHEN x.state IN ('completed','failed','cancelled') THEN x.updated_ms END,
                 coalesce(json_extract(l.doc,'$.graph.name'),'回归样本'),
                 CASE WHEN b.state IN ('cancelled','failed') AND x.state!='completed' THEN b.state ELSE x.state END,
                 json_extract(l.doc,'$.workflowId'),json_extract(l.doc,'$.workflowRevision'),
                 x.agent_id,'replay',l.id,coalesce(json_extract(o.doc,'$.input'),json_extract(x.doc,'$.sampleRef')),
                 json_extract(x.doc,'$.outputs'),json_extract(x.doc,'$.error'),0,x.parent_id,%s,x.id,x.updated_ms,0,x.revision
          FROM quality_cases x JOIN quality_batches b ON b.id=x.parent_id
          LEFT JOIN quality_requests o ON o.id=%s AND o.agent_id=x.agent_id
          LEFT JOIN quality_releases l ON l.id=%s
          WHERE %s='candidate'
        """.formatted(mysql?"x.case_id":"json_extract(x.doc,'$.caseId')",
            mysql?"x.original_run_id":"json_extract(x.doc,'$.originalRunId')",
            mysql?"x.original_run_id":"json_extract(x.doc,'$.originalRunId')",
            mysql?"x.release_id":"json_extract(x.doc,'$.releaseId')",
            mysql?"x.case_side":"json_extract(x.doc,'$.side')");}
    private static final String MATCH = """
          CASE WHEN log_text(r.id,r.original_id,r.release_id,r.batch_id) THEN '编号'
               WHEN log_text(r.name,w.name) THEN '工作流'
               WHEN log_text(r.question) THEN '输入'
               WHEN log_doc(r.answer,r.error) THEN '输出'
        """;
    private static final String MATCH_REPLAY = """
               WHEN r.source='replay' AND EXISTS (
                 SELECT 1 FROM quality_cases side WHERE side.parent_id=r.batch_id
                 AND json_extract(side.doc,'$.caseId')=r.id
                 AND log_doc(json_extract(side.doc,'$.outputs'),json_extract(side.doc,'$.steps'))) THEN '回归'
        """;
    private static final String MATCH_ONLINE = """
               WHEN r.source='online' AND EXISTS(SELECT 1 FROM quality_calls c WHERE c.parent_id=r.id
                 AND (log_text(json_extract(c.doc,'$.operationId'),json_extract(c.doc,'$.nodeId'))
                  OR log_doc(json_quote(json_extract(c.doc,'$.input')),json_quote(json_extract(c.doc,'$.result'))))) THEN '调用'
               WHEN r.archived=1 AND EXISTS(SELECT 1 FROM quality_steps s WHERE s.parent_id=r.id
                 AND (log_text(json_extract(s.doc,'$.name'),json_extract(s.doc,'$.nodeId'))
                  OR log_doc(json_quote(json_extract(s.doc,'$.input')),json_quote(json_extract(s.doc,'$.output'))))) THEN '节点'
        """;
    private static final String MATCH_END = """
               WHEN EXISTS(SELECT 1 FROM run_nodes n WHERE n.run_id=r.id AND n.status NOT IN ('pending','skipped')
                 AND (log_text(n.node_id,n.node_name,n.note) OR log_doc(n.input_json,n.output_json,n.error_json))) THEN '节点'
               WHEN EXISTS(SELECT 1 FROM run_events e WHERE e.run_id=r.id AND e.kind LIKE 'mcp.%'
                 AND log_doc(e.payload_json)) THEN '工具'
          END
        """;

    // 先按详情页规则脱敏再匹配，防止隐藏凭据通过命中数量被探知。
    private static boolean contains(JsonNode n,String term){
        if(n==null||n.isNull())return false;
        if(!n.isContainerNode())return n.asText().toLowerCase(Locale.ROOT).contains(term);
        for(var child:n)if(contains(child,term))return true;
        return false;
    }
    static void install(Connection c,String term)throws SQLException{
        if(Db.mysql(c))return;
        String lower=term.toLowerCase(Locale.ROOT);
        for(boolean json:List.of(false,true)){
            Function.create(c,json?"log_doc":"log_text",new Function(){
                protected void xFunc()throws SQLException{
                    for(int i=0;i<args();i++){
                        String value=value_text(i);
                        if(value==null)continue;
                        boolean match=json?contains(TeamEvidence.display(J.parse(value)),lower):
                                QualityEvidencePolicy.clean(value).toLowerCase(Locale.ROOT).contains(lower);
                        if(match){result(1);return;}
                    }
                    result(0);
                }
            });
        }
    }
    static String diagnostics(){
        return """
              (SELECT count(*) FROM run_events e WHERE e.run_id=r.id AND e.kind='node.degraded') AS degraded_count,
              (SELECT e.node_id FROM run_events e WHERE e.run_id=r.id AND e.kind='node.degraded'
                 AND json_extract(e.payload_json,'$.terminal')=1 LIMIT 1) AS early_exit
              """;
    }
    static void decorate(Connection c,ObjectNode summary,JsonNode r)throws SQLException{
        summary.put("degradedCount",r.path("degraded_count").asInt());
        if(r.hasNonNull("early_exit"))summary.set("terminalNodeId",r.get("early_exit"));
        if(!"online".equals(summary.path("trafficSource").asText()))return;
        var outcomes=Db.all(c,"""
            SELECT state AS status, json_extract(doc,'$.actionType') AS actionType FROM quality_outcomes
            WHERE agent_id=? AND parent_id=? ORDER BY created_ms,id
            """,id(summary,"agentId"),id(summary,"runId"));
        summary.set("outcomes",outcomes);
        var inspection=Db.one(c,"""
            SELECT i.id,i.state,
                MAX(CASE WHEN f.state IN ('fail','confirmed') THEN 1 ELSE 0 END) AS issue,
                MAX(CASE WHEN f.state IN ('unknown','needs_evidence') THEN 1 ELSE 0 END) AS incomplete,
                MAX(CASE WHEN f.state='rejected' THEN 1 ELSE 0 END) AS rejected
            FROM quality_inspection_turns t JOIN quality_inspections i ON i.id=t.parent_id
            LEFT JOIN quality_findings f ON f.agent_id=i.agent_id AND f.parent_id=i.id
                AND json_extract(f.doc,'$.runId')=t.id
            WHERE t.id=? GROUP BY i.id,i.state
            """,id(summary,"runId"));
        if(inspection!=null)summary.set("inspection",inspection);
    }
    static ObjectNode query(Connection c,Map<String,String> q)throws SQLException{
        // 编号完整时先走主键。业务操作号、回归原编号及前缀仍可按关键词查找。
        String term=keyword(q.get("q"));
        if(term.length()==36&&!q.containsKey("runId")&&!q.containsKey("cursor")){
            String id=null;
            try{id=uuid(term);}catch(ApiError ignored){/* 非请求编号仍按普通关键词处理。 */}
            if(id!=null){
                var exact=new HashMap<>(q);
                exact.remove("q");exact.put("runId",id);
                var result=query(c,exact);
                if(!result.path("items").isEmpty()){
                    for(var row:result.path("items"))((ObjectNode)row).put("matchedAt","编号");
                    return result;
                }
            }
        }
        try{return page(c,q);}
        catch(SQLException combined){
            if(q.containsKey("source"))throw combined;
            // 某个档案来源不可读时，按相同权限和游标重查其余来源。真实请求的归属无法判断时不把它算作调试。
            var records=new ArrayList<JsonNode>();
            var missing=J.arr();
            boolean more=false;
            for(String source:List.of("debug","online","replay")){
                var part=new HashMap<>(q);part.put("source",source);
                try{
                    var result=page(c,part);
                    result.path("items").forEach(records::add);
                    more|=result.hasNonNull("nextCursor");
                }catch(SQLException unavailable){missing.add(source);}
            }
            if(missing.size()==3||missing.isEmpty())throw combined;
            records.sort(Comparator.comparing((JsonNode x)->x.path("createdAt").asText())
                .thenComparing(x->x.path("runId").asText()).reversed());
            int size=limit(q.get("limit"),30,100);
            String next=null;
            if((more||records.size()>size)&&!records.isEmpty()){
                var last=records.get(Math.min(size,records.size())-1);
                next=cursor(java.time.Instant.parse(last.path("createdAt").asText()).toEpochMilli(),last.get("runId"));
            }
            return J.obj("items",records.subList(0,Math.min(size,records.size())),"nextCursor",next,"unavailableSources",missing);
        }
    }
    private static ObjectNode page(Connection c,Map<String,String> q)throws SQLException{
        known(q,"runId","workflowId","workflowRevision","q","status","source","agentId","libraryId","from","to","cursor","limit","scope");
        var size=limit(q.get("limit"),30,100);
        String term=keyword(q.get("q")),status=q.get("status"),source=q.get("source");
        if(source!=null&&!Set.of("online","debug","replay").contains(source))throw ApiError.invalid("请求来源无效。");
        if(status!=null&&!Logs.RUN_STATES.contains(status)&&!"completed".equals(status))throw ApiError.invalid("请求状态无效。");
        if(q.containsKey("scope")&&!"all".equals(q.get("scope")))throw ApiError.invalid("检索范围无效。");
        Long rev=number(q.get("workflowRevision"));
        if(rev!=null&&rev<1)throw ApiError.invalid("修订号无效。");
        TeamAccess.checkRevision(c,TeamAccess.current());
        if(Db.mysql(c)){
            var mysql=new MySqlRequestPage(c,q,term,size+1);
            return result(c,mysql.read(),size);
        }
        if(!term.isEmpty())install(c,term);
        boolean online=source==null||"online".equals(source),replay=source==null||"replay".equals(source);
        String records="WITH records AS ("+live(false)+(online?" UNION ALL "+ARCHIVED:"")+(replay?" UNION ALL "+replay(false):"")+") ";
        String match=MATCH+(replay?MATCH_REPLAY:"")+(online?MATCH_ONLINE:"")+MATCH_END;
        var s=new SqlQuery(records+" SELECT r.id,r.created_ms,r.terminal_ms,r.status,r.workflow_id,r.workflow_revision,r.name,"
                +"r.source,r.agent_id,r.release_id,r.archived,r.batch_id,r.original_id,r.question,w.deleted_ms AS workflow_deleted_ms,live.updated_ms,live.last_seq,"
                +diagnostics()+", (SELECT count(*) FROM run_nodes n WHERE n.run_id=r.id AND "+Logs.VISITED+") AS visited, "
                +(term.isEmpty()?"NULL":match)+" AS matched_at FROM records r LEFT JOIN runs live ON live.id=r.id LEFT JOIN workflows w ON w.id=r.workflow_id WHERE 1=1");
        TeamEvidence.filter(c,s,true);
        filters(s,q,online,replay);
        if(!term.isEmpty())s.add(" AND matched_at IS NOT NULL");
        s.add(" ORDER BY r.created_ms DESC,r.id DESC LIMIT ?",size+1);
        return result(c,s.fetch(c),size);
    }
    static void filters(SqlQuery s,Map<String,String> q,boolean online,boolean replay){
        String status=q.get("status"),source=q.get("source");
        Long rev=number(q.get("workflowRevision"));
        if(TeamAccess.current()!=null){
            var agents=TeamAccess.visibleIds("agents");
            var workflows=TeamAccess.visibleIds("workflows");
            s.add(" AND ((r.agent_id IS NOT NULL AND ( ? OR r.agent_id IN (SELECT value FROM json_each(?)))) OR (r.agent_id IS NULL AND (? OR r.workflow_id IN (SELECT value FROM json_each(?)))))",
                agents==null?1:0,J.json(agents==null?Set.of():agents),workflows==null?1:0,J.json(workflows==null?Set.of():workflows));
        }
        s.filter("r.id",optionalId(q,"runId"));
        s.filter("r.workflow_id",optionalId(q,"workflowId"));s.filter("r.agent_id",optionalId(q,"agentId"));
        s.filter("r.workflow_revision",rev);s.filter("r.status",status);s.filter("r.source",source);
        s.dateRange(q,"r.created_ms");
        String library=optionalId(q,"libraryId");
        if(library!=null){
            TeamAccess.require("view","knowledge",library);
            // 只承认当时实际命中的切片。绑定过库、召回为空或后来更换库都不算命中证据。
            s.add("""
                AND (EXISTS(SELECT 1 FROM run_nodes n,json_each(n.output_json,'$.hits') h
                    WHERE n.run_id=r.id AND n.status='succeeded'
                      AND coalesce(json_extract(h.value,'$.libraryId'),json_extract(n.output_json,'$.knowledge.libraryId'))=?)
                """,library);
            if(online)s.add("""
                OR EXISTS(SELECT 1 FROM quality_steps n,json_each(n.doc,'$.output.hits') h
                    WHERE n.parent_id=r.id AND n.state='succeeded'
                      AND coalesce(json_extract(h.value,'$.libraryId'),json_extract(n.doc,'$.output.knowledge.libraryId'))=?)
                """,library);
            if(replay)s.add("""
                OR EXISTS(SELECT 1 FROM quality_cases x,json_each(x.doc,'$.steps') n,json_each(n.value,'$.output.hits') h
                    WHERE x.parent_id=r.batch_id AND json_extract(x.doc,'$.caseId')=r.id AND json_extract(n.value,'$.status')='succeeded'
                      AND coalesce(json_extract(h.value,'$.libraryId'),json_extract(n.value,'$.output.knowledge.libraryId'))=?)
                """,library);
            s.add(")");
        }
        JsonNode pos=position(q.get("cursor"),2);
        if(pos!=null)s.add(" AND (r.created_ms,r.id)<(?,?)",pos.get(0).asLong(),pos.get(1).asText());
    }
    private static ObjectNode result(Connection c,ArrayNode rows,int size)throws SQLException{
        String next=null;
        if(rows.size()>size){rows.remove(size);var last=rows.get(size-1);next=cursor(last.get("created_ms"),last.get("id"));}
        var items=J.arr();long now=Db.now();
        for(var row:rows){
            var h=Logs.requestSummary(row,now);
            String text=QualityEvidencePolicy.clean(row.path("question").asText(""));
            h.put("inputPreview",text.substring(0,Math.min(120,text.length())));
            h.put("trafficSource",id(row,"source")).put("archived",row.path("archived").asBoolean());
            h.set("agentId",row.get("agent_id"));h.set("releaseId",row.get("release_id"));
            h.set("batchId",row.get("batch_id"));h.set("originalRunId",row.get("original_id"));
            h.set("matchedAt",row.get("matched_at"));
            if(!h.path("archived").asBoolean()&&!row.hasNonNull("batch_id"))h.set("visitedCount",row.get("visited"));
            decorate(c,h,row);
            items.add(h);
        }
        return J.obj("items",items,"nextCursor",next);
    }
}

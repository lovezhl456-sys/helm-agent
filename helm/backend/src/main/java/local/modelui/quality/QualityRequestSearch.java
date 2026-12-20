package local.modelui.quality;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.Base64;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.logs.RequestTerms.Match;
import local.modelui.logs.RequestTerms.Ref;
import local.modelui.logs.RequestTerms.Source;
import local.modelui.logs.RequestTerms;
import local.modelui.persistence.Db;
import local.modelui.persistence.SqlQuery;
import local.modelui.quality.data.QualityStore;

/** 质量请求按受理顺序取页。先应用范围和业务条件，再按需读取本页文档和可见调用证据。 */
final class QualityRequestSearch {
    private static final int BATCH=256;
    private static final Set<String> TERMINAL=Set.of("succeeded","failed","cancelled");
    private static final List<String> PRIVATE=List.of("context","conversation","inputDigest");
    private static final String ORDER=" ORDER BY r.created_ms DESC,r.rowid DESC";
    private final Connection c;
    private final boolean mysql,selecting;
    private final int limit;
    private final String term,hash,anchor;
    private final SqlQuery filter=new SqlQuery(" FROM quality_requests r WHERE 1=1");
    private final RequestTerms terms;
    private final Source source;
    private final ArrayNode items=J.arr();
    private long total;
    private boolean after;

    static ObjectNode page(Connection c,ObjectNode query)throws SQLException{
        String term=Checks.keyword(query.path("q").asText(""));
        if(term.length()==36&&!query.hasNonNull("runId")&&!query.hasNonNull("cursor")){
            String exact=null;
            try{exact=Checks.uuid(term);}catch(ApiError ignored){/* 普通编号仍可进行模糊检索。 */}
            if(exact!=null){
                var hit=new QualityRequestSearch(c,query.deepCopy().put("runId",exact)).read();
                if(!hit.path("items").isEmpty())return hit;
            }
        }
        return new QualityRequestSearch(c,query).read();
    }
    private QualityRequestSearch(Connection c,ObjectNode b)throws SQLException{
        this.c=c;mysql=Db.mysql(c);
        selecting="1".equals(b.path("selection").asText());
        source=selecting?Source.SAMPLE:Source.QUALITY;
        limit=b.path("limit").asInt(30);
        if(limit<1||limit>100)throw ApiError.invalid("每页数量须为 1 至 100。");
        term=Checks.keyword(b.path("q").asText(""));
        terms=new RequestTerms(c,term);
        var criteria=b.deepCopy();
        criteria.remove(List.of("limit","cursor","_key","_actor","_source"));
        hash=J.hash(criteria);
        anchor=anchor(b.path("cursor").asText(""));
        after=anchor==null;
        TeamAccess.checkRevision(c,TeamAccess.current());
        if(selecting)filter.add(" AND r.state IN ('succeeded','failed','cancelled') AND "+field("traffic_source","trafficSource")+
                "='online' AND json_extract(r.doc,'$.contentExpired') IS NULL");
        filter.filter("r.agent_id",b.path("agentId").asText(null));
        filter.filter("r.id",value(b,"runId"));
        filter.filter("r.state",value(b,"status"));
        filter.filter("r.parent_id",b.path("sessionKey").asText(null));
        filter.filter(field("traffic_source","trafficSource"),value(b,"trafficSource"));
        filter.filter(field("release_id","releaseId"),value(b,"releaseId"));
        filter.filter(field("experiment_id","assignment.experimentId"),value(b,"experimentId"));
        filter.filter("json_extract(r.doc,'$.sessionId')",value(b,"sessionId"));
        if(b.has("from"))filter.add(" AND json_extract(r.doc,'$.occurredAt')>=?",b.path("from").asText());
        if(b.has("to"))filter.add(" AND json_extract(r.doc,'$.occurredAt')<?",b.path("to").asText());
        if(b.hasNonNull("callId"))filter.add(" AND EXISTS (SELECT 1 FROM quality_calls t WHERE t.parent_id=r.id AND "+
                (mysql?"t.call_id":"json_extract(t.doc,'$.callId')")+"=?)",b.path("callId").asText());
        if(b.hasNonNull("instancePath")){
            filter.add(" AND EXISTS (SELECT 1 FROM quality_steps t WHERE t.parent_id=r.id");
            keyed("instancePath","instance_path_key",b.path("instancePath").asText());
            filter.add(")");
        }
        if(b.hasNonNull("operationId")||b.hasNonNull("outcomeId")){
            filter.add(" AND (EXISTS (SELECT 1 FROM quality_outcomes t WHERE t.parent_id=r.id AND t.agent_id=r.agent_id");
            filter.filter("t.id",b.path("outcomeId").asText(null));
            if(b.hasNonNull("operationId"))keyed("operationId","operation_key",b.path("operationId").asText());
            filter.add(")");
            if(!b.hasNonNull("outcomeId")){
                filter.add(" OR EXISTS (SELECT 1 FROM quality_calls t WHERE t.parent_id=r.id");
                keyed("operationId","operation_key",b.path("operationId").asText());
                filter.add(")");
            }
            filter.add(")");
        }
    }
    private String field(String column,String path){
        return mysql?"r."+column:"json_extract(r.doc,'$."+path+"')";
    }
    private static String value(ObjectNode b,String key){
        String value=b.path(key).asText("");
        return value.isBlank()?null:value;
    }
    private void keyed(String property,String column,String value){
        if(mysql)filter.add(" AND t."+column+"=UNHEX(SHA2(?,256))",value);
        filter.filter("json_extract(t.doc,'$."+property+"')",value);
    }
    private static ApiError expired(){return ApiError.invalid("分页已失效，请从第一页重新查询。");}
    // 与旧版 QualityStore.page 的游标兼容。游标和筛选必须成对使用。
    private String anchor(String cursor){
        if(cursor.isBlank())return null;
        try{
            String[] parts=new String(Base64.getUrlDecoder().decode(cursor),StandardCharsets.UTF_8).split(":",2);
            if(parts.length!=2||!hash.equals(parts[0])||parts[1].isBlank())throw expired();
            return parts[1];
        }catch(IllegalArgumentException bad){throw expired();}
    }
    private static void before(SqlQuery query,long created,long seq){
        query.add(" AND (r.created_ms<? OR (r.created_ms=? AND r.rowid<?))",created,created,seq);
    }
    private ObjectNode read()throws SQLException{
        if(selecting&&term.isEmpty())total=Db.one(c,"SELECT COUNT(*) AS n"+filter.sql(),filter.parameters()).path("n").asLong();
        if(anchor!=null&&(term.isEmpty()||!selecting)){
            var args=new ArrayList<>(filter.arguments());args.add(anchor);
            var pos=Db.one(c,"SELECT r.id,r.created_ms,r.rowid AS seq,r.revision,r.state"+filter.sql()+" AND r.id=?",args.toArray());
            if(pos==null)throw expired();
            if(!term.isEmpty())find(List.of(ref(pos)));
            if(!term.isEmpty()&&!after)throw expired();
            after=true;
            before(filter,pos.path("created_ms").asLong(),pos.path("seq").asLong());
        }
        if(term.isEmpty()){
            filter.add(ORDER+" LIMIT ?",limit+1);
            try(var statement=Db.statement(c,"SELECT r.doc"+filter.sql(),filter.parameters());var rows=statement.executeQuery()){
                while(rows.next())items.add(project((ObjectNode)J.parse(rows.getString(1))));
                terms.loaded(items.size());
            }
        }else search();
        if(!after)throw expired();
        String next=null;
        if(items.size()>limit){
            items.remove(limit);
            next=Base64.getUrlEncoder().withoutPadding().encodeToString((hash+":"+items.get(limit-1).path("id").asText()).getBytes(StandardCharsets.UTF_8));
        }
        if(selecting&&!items.isEmpty())visited();
        var out=J.obj("items",items,"nextCursor",next);
        if(selecting)out.put("total",total);
        terms.report("quality");
        return out;
    }
    private static Ref ref(JsonNode pos){
        return new Ref(pos.path("id").asText(),pos.path("created_ms").asLong(),pos.path("seq").asLong(),pos.path("revision").asLong(),TERMINAL.contains(pos.path("state").asText()));
    }
    private void search()throws SQLException{
        Ref last=null;
        do{
            var keys=new SqlQuery("SELECT r.id,r.created_ms,r.rowid AS seq,r.revision,r.state"+filter.sql());
            keys.bind(filter.parameters());
            if(last!=null)before(keys,last.modified(),last.sequence());
            int window=last==null?16_384:100_000,checked=0;
            keys.add(ORDER+" LIMIT ?",window);
            var candidates=new ArrayList<Ref>();
            last=null;
            try(var statement=Db.statement(c,keys.sql(),keys.parameters())){
                if(mysql)statement.setFetchSize(Integer.MIN_VALUE);
                try(var rows=statement.executeQuery()){
                    while(rows.next()){
                        var ref=new Ref(rows.getString(1),rows.getLong(2),rows.getLong(3),rows.getLong(4),TERMINAL.contains(rows.getString(5)));
                        if(terms.candidate(source,ref))candidates.add(ref);
                        if(++checked==window)last=ref;
                    }
                }
            }
            for(int start=0;start<candidates.size();start+=BATCH){
                find(candidates.subList(start,Math.min(candidates.size(),start+BATCH)));
                if(!selecting&&items.size()>limit)return;
            }
        }while(last!=null);
    }
    private void find(List<Ref> refs)throws SQLException{
        String ids=String.join(",",Collections.nCopies(refs.size(),"?"));
        Object[] args=refs.stream().map(Ref::id).toArray();
        Map<String,ObjectNode> docs=new HashMap<>();
        Map<String,Match> matches=new HashMap<>();
        for(var ref:refs)matches.put(ref.id(),terms.new Match(source,ref));
        try(var statement=Db.statement(c,"SELECT id,doc FROM quality_requests WHERE id IN ("+ids+")",args)){
            if(mysql)statement.setFetchSize(Integer.MIN_VALUE);
            try(var rows=statement.executeQuery()){
                while(rows.next()){
                    var row=project((ObjectNode)J.parse(rows.getString(2)));
                    var match=matches.get(rows.getString(1));
                    if(selecting)match.text("输入",row,"runId","input");
                    else match.doc("请求",row);
                    docs.put(rows.getString(1),row);
                }
            }
        }
        if(!selecting)for(String table:List.of("quality_steps","quality_calls")){
            try(var statement=Db.statement(c,"SELECT parent_id,doc FROM "+table+" WHERE parent_id IN ("+ids+")",args)){
                if(mysql)statement.setFetchSize(Integer.MIN_VALUE);
                try(var rows=statement.executeQuery()){
                    while(rows.next())matches.get(rows.getString(1)).doc("证据",J.parse(rows.getString(2)));
                }
            }
        }
        for(var ref:refs){
            if(matches.get(ref.id()).finish()==null)continue;
            total++;
            if(!after){if(anchor.equals(ref.id()))after=true;}
            else if(items.size()<=limit)items.add(docs.get(ref.id()));
        }
    }
    private ObjectNode project(ObjectNode row){
        if(selecting){
            var compact=J.obj();
            for(String k:List.of("id","agentId","runId","workflowId","workflowRevision","releaseId","status","occurredAt","createdAt","input"))
                if(row.hasNonNull(k))compact.set(k,row.get(k));
            return compact;
        }
        row.remove(PRIVATE);
        return row.put("replayStatus",!row.hasNonNull("terminalMs")?"in_progress":
                row.path("evidenceIndex").path("unknownAttempts").size()>0?"partial":"available");
    }
    private void visited()throws SQLException{
        Map<String,ArrayNode> visits=new HashMap<>();
        for(var row:items)visits.put(row.path("runId").asText(),((ObjectNode)row).putArray("visitedNodes"));
        String ids=String.join(",",Collections.nCopies(visits.size(),"?"));
        try(var s=Db.statement(c,"SELECT parent_id,json_extract(doc,'$.nodeId') FROM quality_steps WHERE parent_id IN ("+ids+") "+
                "AND state NOT IN ('pending','unreached','skipped') ORDER BY created_ms,rowid",visits.keySet().toArray());var rows=s.executeQuery()){
            while(rows.next())if(rows.getString(2)!=null)visits.get(rows.getString(1)).add(rows.getString(2));
        }
    }
}

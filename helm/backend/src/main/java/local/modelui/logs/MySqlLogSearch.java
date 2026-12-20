package local.modelui.logs;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import local.modelui.access.QualityEvidencePolicy;
import local.modelui.access.TeamEvidence;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.logs.RequestTerms.Match;
import local.modelui.persistence.Db;
import local.modelui.persistence.SqlQuery;

/** MySQL 不安装 SQLite 的自定义函数。先限定可见范围，分批加载相关证据，再按详情相同的规则脱敏检索。 */
final class MySqlLogSearch {
    private static final int BATCH=80;
    private final String term;
    private final Connection connection;
    MySqlLogSearch(Connection c,String keyword){connection=c;term=keyword.toLowerCase(Locale.ROOT);}
    private boolean text(JsonNode row,String... fields){
        for(String f:fields)if(row.hasNonNull(f)&&QualityEvidencePolicy.clean(row.path(f).asText()).toLowerCase(Locale.ROOT).contains(term))return true;
        return false;
    }
    private boolean contains(JsonNode n){
        if(n==null||n.isNull())return false;
        if(!n.isContainerNode())return n.asText().toLowerCase(Locale.ROOT).contains(term);
        for(var child:n)if(contains(child))return true;
        return false;
    }
    private boolean document(JsonNode row,String... fields){
        for(String field:fields)if(row.hasNonNull(field)){
            String value=row.get(field).asText();
            JsonNode parsed;
            try{parsed=J.parse(value);}catch(ApiError error){parsed=J.tree(value);}
            if(contains(TeamEvidence.display(parsed)))return true;
        }
        return false;
    }
    private boolean node(JsonNode row){
        return text(row,"node_id","node_name","note")||document(row,"input_json","output_json","error_json");
    }
    private ArrayNode related(String select,Set<String> ids,String filter)throws SQLException{
        if(ids.isEmpty())return J.arr();
        String args=String.join(",",Collections.nCopies(ids.size(),"?"));
        return Db.all(connection,select+" IN ("+args+") "+filter,ids.toArray());
    }
    private Set<List<String>> events(Set<String> ids)throws SQLException{
        var hits=new HashSet<List<String>>();
        for(var row:related("SELECT run_id,node_id,payload_json FROM run_events WHERE run_id",ids,"AND kind LIKE 'mcp.%'"))
            if(document(row,"payload_json"))hits.add(List.of(row.path("run_id").asText(),row.path("node_id").asText()));
        return hits;
    }
    private static String run(JsonNode row){return row.path("run_id").asText();}
    void markNodes(ArrayNode rows,boolean global)throws SQLException{
        var ids=new HashSet<String>();
        for(var r:rows)ids.add(run(r));
        var hits=events(ids);
        for(var row:rows){
            boolean match=node(row)||hits.contains(List.of(run(row),row.path("node_id").asText()))
                ||(global&&text(row,"name","current_name","rid"));
            if(!match)((ObjectNode)row).put("matches",0);
            else if(global)((ObjectNode)row).put("matches",1);
        }
    }
    @FunctionalInterface private interface Reader{void read(ResultSet row)throws SQLException;}
    // 详情、模型输出和工具返回可能很大，只保留当前候选的位图，逐行消费原文。
    private void stream(String query,Set<String> ids,String suffix,Reader reader)throws SQLException{
        if(ids.isEmpty())return;
        String marks=String.join(",",Collections.nCopies(ids.size(),"?"));
        try(var ps=Db.statement(connection,query+" IN ("+marks+") "+suffix,ids.toArray())){
            ps.setFetchSize(Integer.MIN_VALUE);
            try(var rows=ps.executeQuery()){while(rows.next())reader.read(rows);}
        }
    }
    void markRequests(ArrayNode rows,RequestTerms terms,RequestTerms.Source source,Map<String,RequestTerms.Ref> refs)throws SQLException{
        Map<String,RequestTerms.Match> index=new HashMap<>();
        Set<String> ids=new LinkedHashSet<>(),online=new HashSet<>(),archived=new HashSet<>(),batches=new HashSet<>();
        for(var row:rows){
            String id=row.path("id").asText();
            var match=terms.new Match(source,refs.get(row.path("locator").asText()));
            index.put(id,match);
            match.text("编号",row,"id","original_id","release_id","batch_id");
            match.workflow(row);
            match.text("输入",row,"question");
            for(String key:List.of("answer","error"))if(row.hasNonNull(key)){
                if(source==RequestTerms.Source.ARCHIVE){match.doc("输出",row.get(key));continue;}
                String value=row.get(key).asText();
                try{match.doc("输出",J.parse(value));}
                catch(ApiError error){match.plain("输出",value);}
            }
            if(row.hasNonNull("batch_id"))batches.add(row.path("batch_id").asText());
            if("online".equals(row.path("source").asText()))online.add(id);
            if(row.path("archived").asBoolean())archived.add(id);
            else if(!row.hasNonNull("batch_id"))ids.add(id);
        }
        stream("SELECT doc FROM quality_cases WHERE parent_id",batches,"",row->{
            var d=J.parse(row.getString(1));
            var match=index.get(d.path("caseId").asText());
            if(match!=null){match.doc("回归",d.path("steps"));match.doc("回归",d.path("outputs"));}
        });
        for(boolean call:List.of(true,false)){
            String table=call?"quality_calls":"quality_steps",label=call?"调用":"节点";
            stream("SELECT parent_id,doc FROM "+table+" WHERE parent_id",call?online:archived,"",row->{
                var d=J.parse(row.getString(2));
                var match=index.get(row.getString(1));
                match.text(label,d,call?"operationId":"name","nodeId");
                match.doc(label,d.path("input"));
                match.doc(label,d.path(call?"result":"output"));
            });
        }
        stream("SELECT run_id,coalesce(node_id_raw,node_id),node_name,note,input_json,output_json,error_json FROM run_nodes WHERE run_id",
                ids,"AND status NOT IN ('pending','skipped')",row->{
            var match=index.get(row.getString(1));
            for(int i=2;i<=4;i++)match.plain("节点",row.getString(i));
            for(int i=5;i<=7;i++){
                String value=row.getString(i);
                if(value!=null)match.doc("节点",J.parse(value));
            }
        });
        stream("SELECT run_id,payload_json FROM run_events WHERE run_id",ids,"AND kind LIKE 'mcp.%'",row->
                index.get(row.getString(1)).doc("工具",J.parse(row.getString(2))));
        for(var row:rows)((ObjectNode)row).put("matched_at",index.get(row.path("id").asText()).finish());
    }
    ArrayNode pageNodes(SqlQuery query,int limit)throws SQLException{
        ArrayNode selected=J.arr();
        JsonNode last=null;
        while(selected.size()<limit){
            List<Object> args=new ArrayList<>(query.arguments());
            String sql=query.sql();
            if(last!=null){
                sql+=" AND (r.created_ms,r.id,-n.ordinal)<(?,?,?)";
                args.add(last.path("created_ms").asLong());args.add(last.path("rid").asText());
                args.add(-last.path("ordinal").asLong());
            }
            sql+=" ORDER BY r.created_ms DESC,r.id DESC,n.ordinal ASC LIMIT "+BATCH;
            var rows=Db.all(connection,sql,args.toArray());
            markNodes(rows,true);
            for(var row:rows){
                if(row.path("matches").asInt()==1)selected.add(row);
                if(selected.size()==limit)break;
            }
            if(rows.size()<BATCH)break;
            last=rows.get(rows.size()-1);
        }
        return selected;
    }
}

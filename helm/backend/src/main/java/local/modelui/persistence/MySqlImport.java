package local.modelui.persistence;

import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collection;
import java.util.Collections;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import local.modelui.core.HistoryPolicy;
import local.modelui.core.J;

import static local.modelui.persistence.MySqlSchema.hash;
import static local.modelui.persistence.MySqlSchema.scalar;
import static local.modelui.persistence.MySqlSchema.update;

/** 一个快照只对应一个目标代次。批内同时插入、逐值回读并提交检查点，重试时再核对已完成批次。 */
final class MySqlImport {
    private static final String VERSION="sqlite-v8/mysql-014.1";
    private static final Set<String> ORDERED=Set.of("taken_edges","agent_turns","http_asset_heads");
    private static final Set<String> GRAPH=Set.of("node_id","edge_id","from_node","to_node");
    private final Connection dest;
    private final MySqlSource source;
    private final String run;
    private final boolean checkOnly;
    private int batches;
    private long total;
    private MySqlImport(Connection c,MySqlSource source,String run,boolean check){
        this.dest=c;this.source=source;this.run=run;this.checkOnly=check;
    }
    private record Row(long pos,long rowId,Map<String,Object> fields){}
    private static String target(String table){return table.equals("catalog_bindings")?"catalog_resources":table;}
    private static String mapped(String t,String field){
        if(t.equals("catalog_bindings")||t.equals("catalog_categories")||t.equals("kb_scenes")){
            if(field.equals("kind"))return "resource_kind";
            if(field.equals("name"))return "display_name";
        }
        return switch(field){case "bearer","secret"->field+"_ref";default->field;};
    }
    private static long count(Connection c,String name)throws SQLException{
        String filter=name.equals("catalog_bindings")?" WHERE category_id IS NOT NULL":"";
        return Long.parseLong(scalar(c,"SELECT COUNT(*) FROM "+target(name)+filter));
    }
    static void run(Connection c,MySqlSettings cfg,boolean check)throws Exception{
        try(var src=new MySqlSource()){
            if(!SourceHandoff.accepts(c,src.fingerprint))
                throw new IllegalStateException("SOURCE_SNAPSHOT_MISMATCH 仅允许使用最后一次封存的快照。");
            String version=src.columns.containsKey("agent_expired_turns")?VERSION:"sqlite-v8/mysql-015.legacy1";
            String run=scalar(c,"SELECT id FROM helm_import_runs WHERE source_fingerprint=? AND target_generation=? AND transform_version=?",src.fingerprint,cfg.generation,version);
            if(run==null){
                if(check||scalar(c,"SELECT id FROM helm_import_runs LIMIT 1")!=null)throw new IllegalStateException("IMPORT_SOURCE_CHANGED 需使用原始快照或新的隔离目标。");
                for(String table:src.columns.keySet())if(count(c,table)!=0)throw new IllegalStateException("IMPORT_TARGET_NOT_EMPTY "+table);
                run=UUID.randomUUID().toString();
                update(c,"INSERT INTO helm_import_runs(id,source_fingerprint,target_generation,sqlite_version,transform_version,import_state,started_ms,updated_ms) VALUES(?,?,?,8,?,'prepared',?,?)",run,src.fingerprint,cfg.generation,version,Db.now(),Db.now());
            }
            boolean existing="verified".equals(scalar(c,"SELECT import_state FROM helm_import_runs WHERE id=?",run));
            var imp=new MySqlImport(c,src,run,check||existing);
            imp.execute();
        }
    }
    private void state(String value)throws SQLException{
        update(dest,"UPDATE helm_import_runs SET import_state=?,updated_ms=?,verified_ms=? WHERE id=?",value,Db.now(),value.equals("verified")?Db.now():null,run);
    }
    private void execute()throws Exception{
        state(checkOnly?"reconciling":"loading");
        dest.setAutoCommit(false);
        try{
            // 外键依赖的基础表优先；归属必须在资源投影生成后才导入。
            for(String t:source.columns.keySet())if(!t.equals("catalog_bindings"))transfer(t);
            if(!checkOnly){
                MySqlCatalog.rebuild(dest);
                dest.commit();
            }
            if(source.columns.containsKey("catalog_bindings"))transfer("catalog_bindings");
            long gaps=source.columns.containsKey("agent_expired_turns")?0:legacySessions();
            state("reconciling");dest.commit();
            if(!Arrays.equals(source.fingerprint,MySqlSource.digest(source.file)))throw new IllegalStateException("IMPORT_SOURCE_CHANGED");
            for(String name:source.columns.keySet()){
                if(count(dest,name)!=source.counts.get(name))throw new IllegalStateException("IMPORT_COUNT "+name);
            }
            if(!"0".equals(scalar(dest,"""
                SELECT COUNT(*) FROM runs r LEFT JOIN
                (SELECT run_id,MAX(seq) AS high,COUNT(*) AS total FROM run_events GROUP BY run_id) e ON r.id=e.run_id
                WHERE COALESCE(e.high,0)<>r.last_seq OR COALESCE(e.total,0)<>r.last_seq
                """)))throw new IllegalStateException("IMPORT_EVENT_GAP");
            if(!"0".equals(scalar(dest,"SELECT COUNT(*) FROM kb_chunks k LEFT JOIN kb_chunk_catalog i ON i.chunk_id=k.id AND i.revision=k.revision WHERE i.chunk_id IS NULL")))throw new IllegalStateException("IMPORT_KB_INDEX");
            if(!Long.toString(source.counts.get("workflows")).equals(scalar(dest,"SELECT COUNT(*) FROM catalog_workflow_traits")))throw new IllegalStateException("IMPORT_WORKFLOW_INDEX");
            if(batches!=Integer.parseInt(scalar(dest,"SELECT COUNT(*) FROM helm_import_batches WHERE run_id=?",run)))throw new IllegalStateException("IMPORT_UNKNOWN_BATCH");
            MySqlVault.verify(dest);
            state("verified");dest.commit();
            System.out.println(J.json(J.obj("verified",true,"runId",run,"tables",source.counts.size(),"rows",total,"batches",batches,"counts",source.counts,"legacySessionGaps",gaps)));
        }catch(Exception|Error e){
            dest.rollback();state("failed");dest.commit();throw e;
        }finally{dest.setAutoCommit(true);}
    }
    // 派生标志不计入旧库原始行数。用首次导入时间固定保留期，续跑和对账不能因跨天而改变结果。
    private long legacySessions()throws SQLException{
        long started=Long.parseLong(scalar(dest,"SELECT started_ms FROM helm_import_runs WHERE id=?",run));
        boolean create=!checkOnly&&count(dest,"agent_expired_turns")==0;
        long expected=0;
        var batch=new ArrayList<String>(200);
        try(var st=source.incompleteSessions(started-HistoryPolicy.WINDOW_MS);var rows=st.executeQuery()){
            while(rows.next()){
                batch.add(rows.getString(1));
                expected++;
                if(batch.size()==200){legacyBatch(batch,create);batch.clear();}
            }
        }
        if(!batch.isEmpty())legacyBatch(batch,create);
        if(count(dest,"agent_expired_turns")!=expected)throw new IllegalStateException("IMPORT_LEGACY_SESSION_COUNT");
        return expected;
    }
    private void legacyBatch(List<String> batch,boolean create)throws SQLException{
        if(create)try(var st=dest.prepareStatement("INSERT INTO agent_expired_turns(id,session_id) VALUES(?,?)")){
            for(String id:batch){st.setString(1,"legacy:"+id);st.setString(2,id);st.addBatch();}
            st.executeBatch();
        }
        String actual=scalar(dest,"SELECT COUNT(*) FROM agent_expired_turns WHERE id=CONCAT('legacy:',session_id) AND session_id IN ("+args(batch.size())+")",batch.toArray());
        if(!Integer.toString(batch.size()).equals(actual))throw new IllegalStateException("IMPORT_LEGACY_SESSION_MISMATCH");
    }
    private void transfer(String name)throws Exception{
        var fields=source.columns.get(name);
        long order=0;int batch=0,bytes=0;
        List<Row> rows=new ArrayList<>();
        try(var s=source.db.createStatement();var rs=s.executeQuery(source.select(name))){
            while(rs.next()){
                var raw=new LinkedHashMap<String,Object>();
                for(int col=0;col<fields.size();col++){
                    Object val=rs.getObject(col+2);
                    if(val instanceof String text)bytes+=text.length()*3;
                    raw.put(fields.get(col),val);
                }
                rows.add(new Row(++order,rs.getLong(1),raw));
                if(rows.size()>=200||bytes>2_000_000){
                    copy(name,++batch,rows);
                    rows.clear();bytes=0;
                }
            }
            if(!rows.isEmpty()||order==0)copy(name,++batch,rows);
            if(order!=source.counts.get(name))throw new IllegalStateException("IMPORT_ORDER "+name);
            total+=order;
        }
    }
    private Map<String,Object> convert(String name,Row row,boolean insert){
        Map<String,Object> data=new LinkedHashMap<>();
        row.fields.forEach((field,val)->{
            String column=mapped(name,field);
            if(column.equals("resource_kind"))val=MySqlCatalog.kind((String)val);
            if(column.equals("display_name"))data.put("name_key",((String)val).toLowerCase(Locale.ROOT));
            if(column.endsWith("_ref")&&(field.equals("bearer")||field.equals("secret"))&&insert){
                String version=J.hashText(run+"/"+name+"/"+row.rowId+"/"+field);
                val=MySqlVault.save((String)val,version);
                if(val!=null&&Db.probes()&&"vault".equals(System.getenv("MODEL_UI_IMPORT_PHASE")))throw new IllegalStateException("IMPORT_VAULT_WRITTEN");
            }
            if(GRAPH.contains(field)){
                String key=MySqlDialect.graphKey((String)val);
                if((name.equals("run_nodes")&&field.equals("node_id"))||(name.equals("taken_edges")&&field.equals("edge_id"))||name.equals("run_events"))
                    data.put(field+"_raw",Objects.equals(key,val)?null:val);
                val=key;
            }
            data.put(column,val);
        });
        if(name.startsWith("quality_"))data.put("store_seq",row.rowId);
        if(name.equals("quality_jobs")){
            var doc=J.parse((String)data.get("doc"));
            data.put("lease_epoch",doc.path("attempt").asLong());
            boolean claimed=doc.path("status").asText().equals("leased");
            data.put("lease_owner",claimed?doc.path("owner").asText(null):null);
            data.put("lease_until_ms",claimed&&doc.hasNonNull("leaseUntil")?doc.path("leaseUntil").asLong():null);
        }
        if(ORDERED.contains(name)){
            data.put("legacy_rowid",row.rowId);
            data.put("source_order",row.pos);
        }
        return data;
    }
    private static String args(int size){return String.join(",",Collections.nCopies(size,"?"));}
    private static String columns(Collection<String> names){return "\u0060"+String.join("\u0060,\u0060",names)+"\u0060";}
    private void insert(String t,List<Row> rows,Set<String> fields)throws SQLException{
        if(t.equals("catalog_bindings")){
            try(var ps=dest.prepareStatement("UPDATE catalog_resources SET category_id=? WHERE resource_kind=? AND resource_id=?")){
                for(Row r:rows){
                    Map<String,Object> data=convert(t,r,false);
                    ps.setObject(1,data.get("category_id"));ps.setObject(2,data.get("resource_kind"));ps.setObject(3,data.get("resource_id"));
                    ps.addBatch();
                }
                for(int n:ps.executeBatch())if(n==0)throw new IllegalStateException("IMPORT_UNKNOWN_RESOURCE");
            }
            return;
        }
        try(var ps=dest.prepareStatement("INSERT INTO "+t+"("+columns(fields)+") VALUES("+args(fields.size())+")")){
            for(Row r:rows){
                int i=0;
                for(Object value:convert(t,r,true).values())ps.setObject(++i,value);
                ps.addBatch();
            }
            ps.executeBatch();
        }
    }
    private static void digest(MessageDigest sha,Object value){
        if(value==null){sha.update((byte)0);return;}
        sha.update((byte)(value instanceof Number?1:2));
        byte[] b=value.toString().getBytes(StandardCharsets.UTF_8);
        sha.update(ByteBuffer.allocate(8).putLong(b.length).array());sha.update(b);
    }
    private static String keyOf(Map<String,Object> row,List<String> keys){
        return J.json(keys.stream().map(k->Objects.requireNonNull(row.get(k)).toString()).toList());
    }
    private byte[] verifyBatch(String t,List<Map<String,Object>> batch)throws Exception{
        var keys=source.keys.get(t).stream().map(k->mapped(t,k)).toList();
        var fields=batch.get(0).keySet();
        String one="("+args(keys.size())+")";
        String sql="SELECT "+columns(fields)+" FROM "+target(t)+" WHERE ("+columns(keys)+") IN ("+String.join(",",Collections.nCopies(batch.size(),one))+")";
        var actual=new HashMap<String,Map<String,Object>>();
        try(var ps=dest.prepareStatement(sql)){
            int i=0;
            for(var row:batch)for(String k:keys)ps.setObject(++i,row.get(k));
            try(var r=ps.executeQuery()){
                while(r.next()){
                    var stored=new LinkedHashMap<String,Object>();
                    for(String field:fields){
                        Object v=r.getObject(field);
                        if(field.equals("secret_ref")||field.equals("bearer_ref"))v=MySqlVault.load((String)v);
                        stored.put(field,v);
                    }
                    if(actual.put(keyOf(stored,keys),stored)!=null)throw new IllegalStateException("IMPORT_DUPLICATE "+t);
                }
            }
        }
        MessageDigest expected=MessageDigest.getInstance("SHA-256"),read=MessageDigest.getInstance("SHA-256");
        for(var row:batch){
            var stored=actual.remove(keyOf(row,keys));
            if(stored==null)throw new IllegalStateException("IMPORT_MISSING "+t);
            for(String field:fields){
                Object v=row.get(field),w=stored.get(field);
                digest(expected,v);digest(read,w);
                if(!Objects.equals(Objects.toString(v,null),Objects.toString(w,null)))throw new IllegalStateException("IMPORT_FIELD "+t+"."+field);
            }
        }
        byte[] digest=expected.digest();
        if(!actual.isEmpty()||!Arrays.equals(digest,read.digest()))throw new IllegalStateException("IMPORT_DIGEST "+t);
        return digest;
    }
    private void copy(String t,int no,List<Row> rows)throws Exception{
        boolean done=scalar(dest,"SELECT row_count FROM helm_import_batches WHERE run_id=? AND source_table=? AND batch_no=?",run,t,no)!=null;
        List<Map<String,Object>> converted=rows.stream().map(r->convert(t,r,false)).toList();
        if(!done){
            if(checkOnly)throw new IllegalStateException("IMPORT_MISSING_BATCH "+t);
            if(!rows.isEmpty())insert(t,rows,converted.get(0).keySet());
        }
        byte[] digest=rows.isEmpty()?hash(new byte[0]):verifyBatch(t,converted);
        String before=J.json(J.obj("rank",rows.isEmpty()?0:rows.get(0).pos-1));
        String after=J.json(J.obj("rank",rows.isEmpty()?0:rows.get(rows.size()-1).pos));
        if(done){
            if(!"1".equals(scalar(dest,"SELECT COUNT(*) FROM helm_import_batches WHERE run_id=? AND source_table=? AND batch_no=? AND row_count=? AND source_digest=? AND target_digest=? AND cursor_before=CAST(? AS JSON) AND cursor_after=CAST(? AS JSON)",run,t,no,rows.size(),digest,digest,before,after)))
                throw new IllegalStateException("IMPORT_CHANGED_BATCH "+t);
        }else{
            update(dest,"INSERT INTO helm_import_batches VALUES(?,?,?,?,?,?,?,?,?)",run,t,no,before,after,rows.size(),digest,digest,Db.now());
        }
        batches++;
        String point=Db.probes()?System.getenv("MODEL_UI_IMPORT_PHASE"):null;
        if(!done&&"beforeCommit".equals(point))throw new IllegalStateException("IMPORT_BEFORE_COMMIT");
        dest.commit();
        if(!done&&"afterCommit".equals(point))throw new IllegalStateException("IMPORT_AFTER_COMMIT");
        if(!done&&Db.probes()&&Integer.toString(batches).equals(System.getenv("MODEL_UI_IMPORT_STOP_AFTER")))throw new IllegalStateException("IMPORT_INTERRUPTED");
    }
}

package local.modelui.persistence;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.Arrays;
import java.util.List;
import java.util.Objects;
import java.util.Set;
import java.util.regex.MatchResult;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import local.modelui.core.J;

import static local.modelui.persistence.MySqlSchema.scalar;

/** 仅适配应用内部的静态 SQL 片段。值始终走 JDBC 参数，用户输入不会参与语句生成。 */
final class MySqlDialect {
    private static final Pattern EXTRACT=Pattern.compile("json_extract\\(([\\w.]+),\\s*'(\\$[.\\w]+)'\\)");
    private static final Pattern EACH=Pattern.compile("json_each\\(([\\w.?]+)(?:,\\s*'(\\$[.\\w]+)')?\\)(?:\\s+([a-z]+)\\b)?");
    private static final Pattern IGNORE_CASE=Pattern.compile("([\\w.]+) COLLATE NOCASE");
    private static final Set<String> NUMBERS=Set.of("$.round","$.leaseUntil","$.position","$.activeBps","$.targetBps","$.workflowRevision","$.inspection.idleSec");
    private static final Set<String> BOOLEANS=Set.of("$.selectedAttempt","$.terminal","$.evidenceGap","$.monitoringOnly");
    private static final Set<String> ARRAY_OBJECTS=Set.of("$.nodes","$.flows","$.steps","$.hits","$.output.hits");
    private static final Pattern UPSERT=Pattern.compile("ON CONFLICT\\([^)]*\\) DO UPDATE SET ");
    private MySqlDialect(){}
    private static String each(String sql){
        Matcher m=EACH.matcher(sql);
        int count=0;
        StringBuilder out=new StringBuilder();
        while(m.find()){
            String path=Objects.requireNonNullElse(m.group(2),"$");
            String alias=Objects.requireNonNullElse(m.group(3),"part"+(++count));
            String type=ARRAY_OBJECTS.contains(path)?"JSON":"LONGTEXT";
            m.appendReplacement(out,Matcher.quoteReplacement("JSON_TABLE(CAST("+m.group(1)+" AS JSON), '"+path+"[*]' COLUMNS (ord_pos FOR ORDINALITY, value "+type+" PATH '$')) AS "+alias));
        }
        return m.appendTail(out).toString();
    }
    private static String extract(MatchResult m){
        String path=m.group(2);
        String e="JSON_EXTRACT("+m.group(1)+",'"+path+"')";
        if(NUMBERS.contains(path)||path.endsWith("Ms"))return "CAST(NULLIF("+e+",CAST('null' AS JSON)) AS SIGNED)";
        if(BOOLEANS.contains(path))return "(CASE JSON_UNQUOTE("+e+") COLLATE utf8mb4_0900_bin WHEN 'true' THEN 1 WHEN 'false' THEN 0 ELSE CAST(NULLIF("+e+",CAST('null' AS JSON)) AS SIGNED) END)";
        return "CONVERT(JSON_UNQUOTE(NULLIF("+e+",CAST('null' AS JSON))) USING utf8mb4) COLLATE utf8mb4_0900_bin";
    }
    static String sql(String text){
        String sql=text.strip();
        if(sql.contains("sqlite_schema"))
            sql=sql.replace("sqlite_schema WHERE type='table' AND name=","information_schema.tables WHERE table_schema=DATABASE() AND table_name=");
        if(sql.contains("json_each("))sql=each(sql).replace("ord.key","ord.ord_pos");
        if(sql.contains("json_extract("))sql=EXTRACT.matcher(sql).replaceAll(m->Matcher.quoteReplacement(extract(m)));
        if(sql.contains("json_array_length"))sql=sql.replace("json_array_length(","JSON_LENGTH(");
        if(sql.contains("COLLATE NOCASE"))sql=IGNORE_CASE.matcher(sql).replaceAll("lower($1)").replace("lower(x.name)<a.name","lower(x.name)<lower(a.name)").replace("lower(x.name)=a.name","lower(x.name)=lower(a.name)");
        if(sql.contains("rowid"))sql=sql.replace("rowid",(sql.contains("taken_edges")||sql.contains("agent_turns")||sql.contains("http_asset_heads"))?"source_order":"store_seq");
        if(sql.contains("catalog_categories")||sql.contains("catalog_bindings")||sql.contains("kb_scenes"))sql=MySqlCatalog.query(sql);
        if(sql.contains("mcp_server"))sql=sql.replaceAll("\\bbearer\\b","bearer_ref");
        if(sql.contains("http_asset_credentials"))sql=sql.replaceAll("\\bsecret\\b","secret_ref");
        if(sql.contains("ON CONFLICT("))sql=UPSERT.matcher(sql).replaceAll("ON DUPLICATE KEY UPDATE ").replaceAll("excluded\\.(\\w+)","VALUES($1)");
        if(sql.startsWith("INSERT OR IGNORE INTO agent_sessions"))sql=sql.replace("INSERT OR IGNORE","INSERT")+" ON DUPLICATE KEY UPDATE id=id";
        return sql;
    }
    private static final String RESERVED="~helm-sha256-";
    static String graphKey(String value){
        if(value==null||value.codePointCount(0,value.length())<=191&&!value.startsWith(RESERVED))return value;
        return RESERVED+J.hashText(value);
    }
    private static final Pattern NODE_ARG=Pattern.compile("\\b(?:node_id|edge_id|from_node|to_node)\\s*=\\s*\\?");
    private static int index(String sql,int before){
        int i=0;
        for(int n=0;n<before;n++)if(sql.charAt(n)=='?')i++;
        return i;
    }
    private static void key(Object[] args,int i){if(args[i] instanceof String s)args[i]=graphKey(s);}
    static PreparedStatement prepare(Connection c,String text,Object[] values)throws SQLException{
        String sql=sql(text);
        Object[] args=values.clone();
        if(sql.startsWith("INSERT INTO mcp_server"))args[3]=MySqlVault.save((String)args[3]);
        else if(sql.startsWith("UPDATE mcp_servers"))args[2]=MySqlVault.save((String)args[2]);
        else if(sql.startsWith("INSERT INTO http_asset_credentials"))args[2]=MySqlVault.save((String)args[2]);
        else if(sql.startsWith("INSERT INTO run_nodes")||sql.startsWith("INSERT INTO taken_edges")||sql.startsWith("INSERT INTO run_events")){
            boolean events=sql.startsWith("INSERT INTO run_events");
            int i=events?3:1;
            int size=args.length;
            args=Arrays.copyOf(args,size+(events?2:1));
            sql=sql.replaceFirst("\\)\\s*VALUES\\(",events?",node_id_raw,edge_id_raw) VALUES(":
                (sql.startsWith("INSERT INTO run_nodes")?",node_id_raw) VALUES(":",edge_id_raw) VALUES("));
            sql=sql.substring(0,sql.lastIndexOf(')'))+(events?",?,?)":",?)");
            for(int offset=0;offset<(events?2:1);offset++){
                Object val=args[i+offset];
                key(args,i+offset);
                if(!Objects.equals(val,args[i+offset]))args[size+offset]=val;
            }
            if(sql.startsWith("INSERT INTO taken_edges")){key(args,2);key(args,4);}
        }else if(sql.startsWith("INSERT INTO approvals")||sql.startsWith("INSERT INTO model_calls"))key(args,2);
        else if(sql.indexOf('?')>=0){
            Matcher m=NODE_ARG.matcher(sql);
            while(m.find())key(args,index(sql,m.start()));
        }
        return Db.bind(c,sql,args);
    }
    static void resolve(ResultSet r,ObjectNode result)throws SQLException{
        MySqlVault.resolve(result);
        var md=r.getMetaData();
        for(int i=1;i<=md.getColumnCount();i++){
            String field=md.getColumnName(i),alias=md.getColumnLabel(i);
            if(!Set.of("node_id","edge_id","from_node","to_node").contains(field))continue;
            String value=result.path(alias).asText("");
            if(!value.startsWith(RESERVED))continue;
            boolean edge="edge_id".equals(field);
            String column=edge?"edge_id":"node_id";
            String raw=result.path(column+"_raw").asText(null);
            if(raw==null){
                Connection c=r.getStatement().getConnection();
                raw=scalar(c,"SELECT "+column+"_raw FROM "+(edge?"taken_edges":"run_nodes")+" WHERE "+column+"=? LIMIT 1",value);
            }
            if(raw==null||!value.equals(graphKey(raw)))throw new SQLException("图内长标识缺失。");
            result.put(alias,raw);
        }
        result.remove(List.of("node_id_raw","edge_id_raw","legacy_rowid","source_order","pending_slot"));
    }
}

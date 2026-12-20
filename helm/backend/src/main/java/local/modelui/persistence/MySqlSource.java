package local.modelui.persistence;

import com.fasterxml.jackson.databind.JsonNode;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TreeMap;
import java.util.TreeSet;
import local.modelui.core.J;

import static local.modelui.persistence.MySqlSchema.resource;
import static local.modelui.persistence.MySqlSchema.scalar;

/** 仅接收已封存、无 WAL 的单文件快照，全程不以可写模式打开 SQLite。 */
final class MySqlSource implements AutoCloseable {
    final Connection db;
    final Path file;
    final byte[] fingerprint;
    final Map<String,List<String>> columns=new LinkedHashMap<>(),keys=new HashMap<>();
    final Map<String,Long> counts=new TreeMap<>();
    private static final List<String> ORDER=List.of("workflows","runs","run_nodes","taken_edges","approvals","model_calls","run_events",
        "mcp_servers","mcp_server_versions","agents","agent_graph_bases","agent_sessions","agent_turns","agent_scoped_sessions",
        "agent_expired_turns","functions","function_versions","http_asset_heads","http_asset_credentials","http_asset_versions",
        "kb_libraries","kb_chunks","kb_library_tags","kb_submissions","kb_scenes","kb_library_scenes","catalog_categories",
        "team_settings","team_members","team_audit","team_tasks","resource_evidence");
    static byte[] digest(Path file)throws Exception{
        var sha=MessageDigest.getInstance("SHA-256");
        try(var in=Files.newInputStream(file)){
            byte[] chunk=new byte[65536];int n;
            while((n=in.read(chunk))!=-1)sha.update(chunk,0,n);
        }
        return sha.digest();
    }
    MySqlSource()throws Exception{
        String source=System.getenv("MODEL_UI_SQLITE_SNAPSHOT");
        if(source==null)throw new IllegalStateException("MISSING_SNAPSHOT");
        file=Path.of(source).toAbsolutePath();
        if(!Files.isRegularFile(file,LinkOption.NOFOLLOW_LINKS)||Files.exists(Path.of(file+"-wal"))||Files.exists(Path.of(file+"-journal")))
            throw new IllegalStateException("UNSEALED_SNAPSHOT 需要独立的 SQLite 一致性快照。");
        fingerprint=digest(file);
        db=DriverManager.getConnection("jdbc:sqlite:"+file.toUri().toASCIIString()+"?mode=ro&immutable=1");
        try{check();}catch(Exception|Error e){db.close();throw e;}
    }
    private static String normalize(String s){
        StringBuilder text=new StringBuilder();
        var tokens=java.util.regex.Pattern.compile("'(?:''|[^'])*'|[^']+").matcher(s);
        while(tokens.find()){
            String token=tokens.group();
            text.append(token.charAt(0)==39?token:token.toLowerCase(Locale.ROOT).replaceAll("\\s+","").replace("ifnotexists",""));
        }
        return text.toString();
    }
    private static JsonNode inventory(String name)throws Exception{
        return J.parse(new String(resource(name),StandardCharsets.UTF_8));
    }
    private void check()throws Exception{
        if(!"8".equals(scalar(db,"PRAGMA user_version"))||!"ok".equals(scalar(db,"PRAGMA integrity_check"))
            ||scalar(db,"PRAGMA foreign_key_check")!=null||!"UTF-8".equals(scalar(db,"PRAGMA encoding")))
            throw new IllegalStateException("SOURCE_INVALID SQLite 版本、约束或编码不符合要求。");
        JsonNode before=inventory("source-inventory.json").path("tables");
        JsonNode delta=inventory("source-extensions.json");
        Map<String,String> knownIndexes=new HashMap<>();
        for(var t:before)for(var x:t.path("indexes"))knownIndexes.put(x.path("name").asText(),x.path("definition").asText());
        int legacy=knownIndexes.size();
        for(var x:delta.path("indexes"))knownIndexes.put(x.path("name").asText(),x.path("definition").asText());
        var seen=new TreeSet<String>();
        var indexes=new HashSet<String>();
        try(var s=db.createStatement();var r=s.executeQuery("SELECT type,name,sql FROM sqlite_schema WHERE sql IS NOT NULL AND substr(lower(name),1,7)<>'sqlite_'")){
            while(r.next()){
                String name=r.getString(2),definition=r.getString(3);
                if(r.getString(1).equals("index")){
                    if(!knownIndexes.containsKey(name)||!normalize(knownIndexes.get(name)).equals(normalize(definition)))
                        throw new IllegalStateException("SOURCE_INDEX_MISMATCH "+(knownIndexes.containsKey(name)?name:"未知索引"));
                    indexes.add(name);continue;
                }
                JsonNode expected=before.has(name)?before.path(name):delta.path("tables").path(name);
                if(expected.isMissingNode()||!r.getString(1).equals("table"))throw new IllegalStateException("SOURCE_UNKNOWN_OBJECT 未识别的源对象。");
                if(!normalize(definition).equals(normalize(expected.path("create").asText())))throw new IllegalStateException("SOURCE_TABLE_MISMATCH "+name);
                seen.add(name);
            }
        }
        for(var t:before)for(var x:t.path("indexes"))if(!indexes.contains(x.path("name").asText()))throw new IllegalStateException("SOURCE_MISSING_INDEX");
        for(var it=before.fieldNames();it.hasNext();){
            String name=it.next();
            if(!seen.contains(name))throw new IllegalStateException("SOURCE_MISSING_TABLE "+name);
        }
        if(seen.stream().anyMatch(n->n.startsWith("team_"))&&seen.stream().filter(n->n.startsWith("team_")).count()!=4)
            throw new IllegalStateException("SOURCE_INCOMPLETE_TEAM");
        // 分类和场景分别与其绑定表同事务建立。整组未启用可兼容，只有一张时无法证明归属未丢失。
        if(seen.contains("catalog_categories")!=seen.contains("catalog_bindings"))
            throw new IllegalStateException("SOURCE_INCOMPLETE_CATALOG");
        if(seen.contains("kb_scenes")!=seen.contains("kb_library_scenes"))
            throw new IllegalStateException("SOURCE_INCOMPLETE_SCENES");
        var order=new ArrayList<>(ORDER);
        for(String table:seen)if(table.startsWith("quality_"))order.add(table);
        order.add("catalog_bindings");
        if(!order.containsAll(seen))throw new IllegalStateException("SOURCE_UNMAPPED_TABLE");
        for(String name:order){
            if(!seen.contains(name))continue;
            var expected=before.has(name)?before.path(name):delta.path("tables").path(name);
            List<String> fields=new ArrayList<>();var key=new TreeMap<Integer,String>();
            try(var s=db.createStatement();var row=s.executeQuery("PRAGMA table_info("+name+")")){
                while(row.next()){
                    fields.add(row.getString("name"));
                    if(row.getInt("pk")>0)key.put(row.getInt("pk"),row.getString("name"));
                }
            }
            if(!expected.path("columns").equals(J.tree(fields))||key.isEmpty())throw new IllegalStateException("SOURCE_COLUMNS_MISMATCH "+name);
            columns.put(name,List.copyOf(fields));keys.put(name,List.copyOf(key.values()));
            for(String k:key.values())if(scalar(db,"SELECT 1 FROM "+name+" WHERE "+k+" IS NULL LIMIT 1")!=null)throw new IllegalStateException("SOURCE_NULL_KEY "+name);
            counts.put(name,Long.valueOf(scalar(db,"SELECT COUNT(*) FROM "+name)));
        }
        System.out.println(J.json(J.obj("sourceTables",seen.size(),"sourceIndexes",indexes.size(),"baselineIndexes",legacy,
            "degradedIndex",indexes.contains("degraded_events_by_run"),"columns",columns.values().stream().mapToInt(List::size).sum())));
    }
    // 旧版尚无防重表。只在冻结源上按 AgentHistory.install 的规则找出缺失历史的调试会话。
    // 先取最早留存回合，不能用后续回合自带的正常上下文判定缺失。
    PreparedStatement incompleteSessions(long cutoff)throws SQLException{
        var st=db.prepareStatement("""
            SELECT s.id FROM agent_sessions s
            LEFT JOIN runs r ON r.id=(
                SELECT t.run_id FROM agent_turns t WHERE t.session_id=s.id ORDER BY t.rowid LIMIT 1
            )
            WHERE (r.id IS NULL AND (s.created_ms<=? OR
                EXISTS(SELECT 1 FROM agent_scoped_sessions v WHERE v.scope_key='debug:'||s.id)))
               OR (r.id IS NOT NULL AND CASE WHEN json_valid(r.model_profile_json) THEN
                   json_array_length(r.model_profile_json,'$.conversation')>0
                   OR EXISTS(SELECT 1 FROM json_each(r.model_profile_json,'$.sessionVariables'))
                   ELSE 1 END)
            ORDER BY s.id
            """);
        st.setLong(1,cutoff);
        return st;
    }
    String select(String name){
        if(name.equals("catalog_categories"))return """
            WITH RECURSIVE tree(id,depth) AS (
                SELECT id,0 FROM catalog_categories WHERE parent_id IS NULL
                UNION ALL SELECT child.id,t.depth+1 FROM tree t JOIN catalog_categories child ON child.parent_id=t.id
            )
            SELECT c.rowid,c.* FROM catalog_categories c JOIN tree t ON c.id=t.id ORDER BY t.depth,c.rowid
            """;
        return "SELECT rowid,* FROM "+name+" ORDER BY rowid";
    }
    @Override public void close()throws SQLException{db.close();}
}

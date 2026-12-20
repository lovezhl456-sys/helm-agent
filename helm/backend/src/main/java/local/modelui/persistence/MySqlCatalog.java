package local.modelui.persistence;

import java.sql.Connection;
import java.sql.SQLException;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Objects;
import java.util.Set;
import local.modelui.core.J;
import local.modelui.core.WorkflowDefaults;

import static local.modelui.persistence.MySqlSchema.scalar;
import static local.modelui.persistence.MySqlSchema.update;

/** 目录、归属、标签和检索投影和业务数据使用同一个事务。 */
public final class MySqlCatalog {
    private static final String KIND="CASE resource_kind WHEN 'knowledge' THEN 'knowledge' ELSE CONCAT(resource_kind,'s') END";
    private static final String CATS="(SELECT id,"+KIND+" AS kind,parent_id,display_name AS name,revision FROM catalog_categories)";
    private static final String BINDINGS="(SELECT "+KIND+" AS kind,resource_id,category_id FROM catalog_resources WHERE category_id IS NOT NULL)";
    private static final String SCENES="(SELECT id,display_name AS name,revision FROM kb_scenes)";
    private static final ThreadLocal<Set<String>> CHUNKS=new ThreadLocal<>();
    static void begin(){CHUNKS.set(new LinkedHashSet<>());}
    static void end(){CHUNKS.remove();}
    static void flush(Connection c)throws SQLException{
        if(CHUNKS.get()!=null&&!CHUNKS.get().isEmpty())chunks(c,CHUNKS.get());
    }
    public static String kind(String name){
        return switch(name){case "knowledge"->name;case "agents","workflows","functions"->name.substring(0,name.length()-1);
            default->throw new IllegalArgumentException("未知目录类型");};
    }
    static String query(String sql){
        if(!sql.startsWith("SELECT")&&!sql.startsWith("WITH"))return sql;
        sql=sql.replace("SELECT parent_id,name FROM catalog_categories","SELECT parent_id,CAST(name AS CHAR(16000)) FROM catalog_categories")
            .replace("SELECT ? UNION","SELECT CAST(? AS CHAR(191)) UNION")
            .replace("kb_scenes WHERE name=?","kb_scenes WHERE lower(name)=lower(?)");
        for(String table:List.of("catalog_categories","catalog_bindings","kb_scenes")){
            String sub=switch(table){case "catalog_categories"->CATS;case "kb_scenes"->SCENES;default->BINDINGS;};
            sql=sql.replaceAll("(FROM|JOIN) "+table+"\\b(?=\\s+(?:WHERE|JOIN|ORDER|LEFT|UNION|GROUP)\\b|\\)|$)","$1 "+sub+" "+table+"_view");
            sql=sql.replace("catalog_categories.id=a.id","catalog_categories_view.id=a.id");
        }
        // 带显式别名的表使用相同读投影。避免对投影内基础表再次替换。
        sql=sql.replaceAll("(FROM|JOIN) catalog_categories (?=[a-z]+\\b)","$1 "+CATS+" ")
               .replaceAll("(FROM|JOIN) catalog_bindings (?=[a-z]+\\b)","$1 "+BINDINGS+" ")
               .replaceAll("(FROM|JOIN) kb_scenes (?=[a-z]+\\b)","$1 "+SCENES+" ");
        return sql;
    }
    private static final String[] COLUMNS={"agent_id","workflow_id","library_id","function_id"};
    private static final List<String> KINDS=List.of("agent","workflow","knowledge","function");
    static void resource(Connection c,String k,String key)throws SQLException{
        String src=switch(k){
            case "agent"->"SELECT id,JSON_UNQUOTE(JSON_EXTRACT(config,'$.name')) AS title,updated_ms AS stamp,NULL AS deleted FROM agents";
            case "workflow"->"SELECT id,name AS title,updated_ms AS stamp,deleted_ms AS deleted FROM workflows";
            case "knowledge"->"SELECT id,name AS title,updated AS stamp,NULL AS deleted FROM kb_libraries";
            case "function"->"SELECT id,name AS title,NULL AS stamp,NULL AS deleted FROM functions";
            default->throw new SQLException("目录类型无效。");
        };
        if(key!=null)src+=" WHERE id=?";
        String columns="resource_kind,resource_id,"+COLUMNS[KINDS.indexOf(k)]+",display_name,name_key,updated_ms,deleted_ms";
        String stmt="INSERT INTO catalog_resources("+columns+") SELECT '"+k+"',id,id,title,LOWER(title),stamp,deleted FROM ("+src+
            ") proj ON DUPLICATE KEY UPDATE display_name=title,name_key=LOWER(title),updated_ms=stamp,deleted_ms=deleted";
        update(c,stmt,key==null?new Object[0]:new Object[]{key});
        if(!k.equals("workflow")&&!k.equals("agent"))return;
        String filter=key==null?"":k.equals("workflow")?" WHERE w.id=?":" WHERE a.id=?";
        String traits="""
            INSERT INTO catalog_workflow_traits(workflow_id,owner_agent_id,workflow_role)
            SELECT flow,owner,role_name FROM (
              SELECT w.id AS flow,a.id AS owner,
                CASE WHEN a.id IS NOT NULL THEN 'agent_main' WHEN w.id=? THEN 'agent_template'
                WHEN JSON_UNQUOTE(JSON_EXTRACT(w.graph_json,'$.workflowType')) COLLATE utf8mb4_0900_bin='general' THEN 'preprocessor'
                ELSE 'business' END AS role_name
              FROM workflows w LEFT JOIN agents a ON a.workflow_id=w.id
            """+filter+") proj ON DUPLICATE KEY UPDATE owner_agent_id=owner,workflow_role=role_name";
        update(c,traits,key==null?new Object[]{WorkflowDefaults.AGENT_TEMPLATE}:new Object[]{WorkflowDefaults.AGENT_TEMPLATE,key});
    }
    static void paths(Connection c,String k)throws SQLException{
        update(c,"DELETE FROM catalog_category_paths WHERE resource_kind=?",k);
        update(c,"""
            INSERT INTO catalog_category_paths(resource_kind,ancestor_id,descendant_id,depth)
            WITH RECURSIVE all_paths(ancestor_id,descendant_id,depth) AS (
                SELECT id,id,0 FROM catalog_categories WHERE resource_kind=?
                UNION ALL
                SELECT p.ancestor_id,t.id,p.depth+1 FROM all_paths p
                JOIN catalog_categories t ON t.parent_id=p.descendant_id AND t.resource_kind=?
            )
            SELECT ?,ancestor_id,descendant_id,depth FROM all_paths
            """,k,k,k);
        update(c,"UPDATE catalog_tree_versions SET tree_revision=tree_revision+1 WHERE resource_kind=?",k);
    }
    // 子树内部路径保持不动。这里只替换「外部祖先 → 子树」的关系，改名完全不触碰路径表。
    private static void move(Connection c,String k,String node,String parent)throws SQLException{
        update(c,"""
            DELETE p FROM catalog_category_paths p
            JOIN catalog_category_paths ancestor ON ancestor.resource_kind=p.resource_kind
              AND ancestor.descendant_id=? AND ancestor.depth>0 AND ancestor.ancestor_id=p.ancestor_id
            JOIN catalog_category_paths subtree ON subtree.resource_kind=p.resource_kind
              AND subtree.ancestor_id=? AND subtree.descendant_id=p.descendant_id
            WHERE p.resource_kind=?
            """,node,node,k);
        if(!parent.isEmpty())update(c,"""
            INSERT INTO catalog_category_paths(resource_kind,ancestor_id,descendant_id,depth)
            SELECT a.resource_kind,a.ancestor_id,s.descendant_id,a.depth+1+s.depth
            FROM catalog_category_paths a JOIN catalog_category_paths s ON s.resource_kind=a.resource_kind
            WHERE a.resource_kind=? AND a.descendant_id=? AND s.ancestor_id=?
            """,k,parent,node);
    }
    // 目录操作不能单独提交，否则 SQL 分类约束和页面看到的名称会发生偏离。
    static Integer change(Connection c,String sql,Object[] a)throws SQLException{
        if(sql.startsWith("INSERT INTO catalog_categories")){
            String k=kind((String)a[1]);
            int n=update(c,"INSERT INTO catalog_categories(id,resource_kind,parent_id,display_name,name_key) VALUES(?,?,NULLIF(?,''),?,LOWER(?))",a[0],k,a[2],a[3],a[3]);
            update(c,"INSERT INTO catalog_category_paths SELECT resource_kind,ancestor_id,?,depth+1 FROM catalog_category_paths WHERE resource_kind=? AND descendant_id=?",a[0],k,a[2]);
            update(c,"INSERT INTO catalog_category_paths VALUES(?,?,?,0)",k,a[0],a[0]);
            update(c,"UPDATE catalog_tree_versions SET tree_revision=tree_revision+1 WHERE resource_kind=?",k);
            return n;
        }
        if(sql.startsWith("UPDATE catalog_categories")){
            String k=scalar(c,"SELECT resource_kind FROM catalog_categories WHERE id=?",a[2]);
            String before=scalar(c,"SELECT COALESCE(parent_id,'') FROM catalog_categories WHERE resource_kind=? AND id=?",k,a[2]);
            int n=update(c,"UPDATE catalog_categories SET parent_id=NULLIF(?,''),display_name=?,name_key=LOWER(?),revision=revision+1 WHERE resource_kind=? AND id=?",a[0],a[1],a[1],k,a[2]);
            if(n>0){
                if(!Objects.equals(a[0],before))move(c,k,(String)a[2],(String)a[0]);
                update(c,"UPDATE catalog_tree_versions SET tree_revision=tree_revision+1 WHERE resource_kind=?",k);
            }
            return n;
        }
        if(sql.startsWith("DELETE FROM catalog_categories")){
            update(c,"UPDATE catalog_tree_versions SET tree_revision=tree_revision+1 WHERE resource_kind=(SELECT resource_kind FROM catalog_categories WHERE id=?)",a);
            update(c,"DELETE FROM catalog_category_paths WHERE descendant_id=?",a);
            return update(c,sql,a);
        }
        if(sql.startsWith("INSERT INTO catalog_bindings")){
            return update(c,"UPDATE catalog_resources SET category_id=? WHERE resource_kind=? AND resource_id=?",a[2],kind((String)a[0]),a[1]);
        }
        if(sql.startsWith("DELETE FROM catalog_bindings")){
            String k=a.length==2?kind((String)a[0]):sql.contains("'workflows'")?"workflow":"knowledge";
            return update(c,"UPDATE catalog_resources SET category_id=NULL WHERE resource_kind=? AND resource_id=?",k,a[a.length-1]);
        }
        if(sql.startsWith("INSERT INTO kb_scenes"))
            return update(c,"INSERT INTO kb_scenes(id,display_name,name_key) VALUES(?,?,LOWER(?))",a[0],a[1],a[1]);
        if(sql.startsWith("UPDATE kb_scenes"))
            return update(c,"UPDATE kb_scenes SET display_name=?,name_key=LOWER(?),revision=revision+1 WHERE id=?",a[0],a[0],a[1]);
        if(sql.startsWith("DELETE FROM kb_chunks")){
            update(c,"DELETE FROM kb_chunk_tag_links WHERE chunk_id=?",a[0]);
            update(c,"DELETE FROM kb_chunk_catalog WHERE chunk_id=?",a[0]);
        }
        if(sql.startsWith("DELETE FROM kb_libraries")){
            invalidateVisibility(c,"knowledge");
            update(c,"DELETE l FROM kb_chunk_tag_links l JOIN kb_chunks k ON k.id=l.chunk_id WHERE k.library_id=?",a);
            update(c,"DELETE FROM kb_chunk_catalog WHERE library_id=?",a);
            update(c,"DELETE FROM kb_library_tag_links WHERE library_id=?",a);
            update(c,"DELETE FROM catalog_resources WHERE library_id=?",a);
        }
        return null;
    }
    private static void invalidateVisibility(Connection c,String kind)throws SQLException{
        update(c,"UPDATE catalog_tree_versions SET visibility_revision=visibility_revision+1 WHERE resource_kind=?",kind);
    }
    static void after(Connection c,String sql,Object[] args)throws SQLException{
        if(sql.startsWith("UPDATE workflows SET deleted_ms="))invalidateVisibility(c,"workflow");
        if(sql.startsWith("INSERT INTO kb_library_tags"))tags(c,false,Set.of((String)args[0]));
        else if(sql.startsWith("INSERT INTO kb_chunks")||sql.startsWith("UPDATE kb_chunks SET content=")||sql.startsWith("UPDATE kb_chunks SET line=")){
            int at=sql.startsWith("INSERT")?0:sql.contains("AND library_id=")?args.length-3:args.length-1;
            CHUNKS.get().add((String)args[at]);
        }else if(sql.startsWith("INSERT INTO ")||sql.startsWith("UPDATE ")){
            String table=sql.substring(sql.startsWith("INSERT")?12:7).split("[ (]",2)[0];
            int index=switch(table){case "agents"->0;case "workflows"->1;case "kb_libraries"->2;case "functions"->3;default->-1;};
            if(index>=0)resource(c,KINDS.get(index),(String)args[sql.startsWith("INSERT")?0:args.length-1]);
        }
    }
    private static String keys(Set<String> ids,String field){
        return ids==null?"":" WHERE "+field+" IN (SELECT value FROM JSON_TABLE(?, '$[*]' COLUMNS(value VARCHAR(191) PATH '$')) AS ids)";
    }
    private static void tags(Connection c,boolean chunks,Set<String> ids)throws SQLException{
        String owner=chunks?"chunk_id":"library_id",column=chunks?"k.id":"k.library_id";
        String from=chunks?"kb_chunks k JOIN JSON_TABLE(k.content,'$.tags[*]' COLUMNS(tag VARCHAR(191) PATH '$')) AS t":
            "kb_library_tags k JOIN JSON_TABLE(k.tags,'$[*]' COLUMNS(tag VARCHAR(191) PATH '$')) AS t";
        String dest=chunks?"kb_chunk_tag_links":"kb_library_tag_links";
        Object[] arg=ids==null?new Object[0]:new Object[]{J.json(ids)};
        update(c,"DELETE FROM "+dest+keys(ids,owner),arg);
        update(c,"INSERT INTO kb_tag_dictionary SELECT digest,label FROM (SELECT DISTINCT SHA2(t.tag,256) AS digest,t.tag AS label FROM "+
            from+keys(ids,column)+") labels WHERE TRUE ON DUPLICATE KEY UPDATE tag_value=label",arg);
        update(c,"INSERT INTO "+dest+" SELECT DISTINCT "+column+",SHA2(t.tag,256) FROM "+from+keys(ids,column),arg);
    }
    static void chunks(Connection c,Set<String> ids)throws SQLException{
        tags(c,true,ids);
        Object[] arg=ids==null?new Object[0]:new Object[]{J.json(ids)};
        update(c,"DELETE FROM kb_chunk_catalog"+keys(ids,"chunk_id"),arg);
        update(c,"""
            INSERT INTO kb_chunk_catalog
            SELECT k.id,k.library_id,k.kind,k.active,k.source,UNHEX(SHA2(k.source,256)),
                LEFT(COALESCE(JSON_UNQUOTE(JSON_EXTRACT(k.content,'$.title')),''),8000),
                CONCAT_WS(' ',k.source,k.sheet,JSON_UNQUOTE(JSON_EXTRACT(k.content,'$.title')),
                JSON_UNQUOTE(JSON_EXTRACT(k.content,'$.text')),JSON_UNQUOTE(JSON_EXTRACT(k.content,'$.searchText')),
                JSON_UNQUOTE(JSON_EXTRACT(k.content,'$.alternatives')),JSON_UNQUOTE(JSON_EXTRACT(k.content,'$.tags'))),k.revision
            FROM kb_chunks k
            """+keys(ids,"k.id"),arg);
    }
    static void rebuild(Connection c)throws SQLException{
        for(String k:KINDS){paths(c,k);resource(c,k,null);}
        tags(c,false,null);
        chunks(c,null);
    }
}

package local.modelui.resources;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.StringJoiner;
import java.util.TreeMap;
import java.util.TreeSet;
import java.util.UUID;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.core.ServerSettings;
import local.modelui.core.WorkflowDefaults;
import local.modelui.persistence.Db;
import local.modelui.persistence.MySqlCatalog;
import local.modelui.persistence.SqlQuery;
import local.modelui.web.protocol.ApiSupport;
import local.modelui.workflow.GeneralWorkflows;
import local.modelui.workflow.Workflows;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestMethod;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import static local.modelui.core.Checks.id;
import static local.modelui.core.Checks.keyword;
import static local.modelui.core.Checks.known;
import static local.modelui.core.Checks.limit;
import static local.modelui.core.Checks.name;
import static local.modelui.core.Checks.positive;
import static local.modelui.core.Checks.uuid;
import static local.modelui.persistence.Db.all;
import static local.modelui.persistence.Db.exec;
import static local.modelui.persistence.Db.mysql;
import static local.modelui.persistence.Db.one;
import static local.modelui.persistence.Db.statement;
import static local.modelui.resources.catalog.CatalogBindings.category;
import static local.modelui.resources.catalog.CatalogBindings.conflict;

/** 只保存管理归属。绑定和实际运行均不从分类或场景推导。 */
@RestController
@RequestMapping(ServerSettings.PREFIX+"/catalog/{kind}")
final class ResourceCatalog {
    private final Db db;
    // 分页快照只保存有序 ID。服务重启或过期后客户端保留筛选重新检索。
    private static final long SNAPSHOT_BUDGET=48L*1024*1024;
    private record PageSet(String kind,String query,long expires,long visibility,long weight,List<String> ids){}
    private final Map<String,PageSet> pagesByToken=new LinkedHashMap<>(32,.75f,true);
    private static long visibility(Connection c,String kind)throws SQLException{
        if(!Db.mysql(c))return -1;
        return one(c,"SELECT visibility_revision AS v FROM catalog_tree_versions WHERE resource_kind=?",MySqlCatalog.kind(kind)).path("v").asLong();
    }
    private synchronized String remember(String kind,String query,long revision,List<String> ids,long weight){
        long now=System.nanoTime();
        pagesByToken.values().removeIf(v->v.expires()<now);
        long used=pagesByToken.values().stream().mapToLong(PageSet::weight).sum();
        while(!pagesByToken.isEmpty()&&(pagesByToken.size()>=96||used+weight>SNAPSHOT_BUDGET)){
            used-=pagesByToken.remove(pagesByToken.keySet().iterator().next()).weight();
        }
        String token=UUID.randomUUID().toString();
        pagesByToken.put(token,new PageSet(kind,query,now+300_000_000_000L,revision,weight,List.copyOf(ids)));
        return token;
    }
    private synchronized PageSet recover(String token,String kind,String query){
        var set=pagesByToken.get(token);
        if(set==null||set.expires()<System.nanoTime()||!kind.equals(set.kind())||!query.equals(set.query()))
            throw expired();
        return set;
    }
    private static ApiError expired(){
        return new ApiError(409,"PAGE_EXPIRED","目录已变化或记录过期，请重新查询。");
    }
    private static final Map<String,String> RESOURCES=Map.of(
        "agents","SELECT id,json_extract(config,'$.name') AS name,revision,template_revision AS templateRevision,updated_ms AS updated FROM agents",
        "functions","SELECT id,name,revision,latest AS latestVersion FROM functions",
        "knowledge","SELECT k.id,k.name,k.revision,k.updated,coalesce(t.tags,'[]') AS savedTags FROM kb_libraries k LEFT JOIN kb_library_tags t ON k.id=t.library_id",
        "workflows","""
            SELECT w.id,w.name,w.revision,w.updated_ms AS updated,a.id AS agentId,json_extract(a.config,'$.name') AS agentName,json_extract(w.graph_json,'$.outputKey') AS outputKey,json_extract(w.graph_json,'$.sourceScene') AS sourceScene,
              CASE WHEN w.id='%s' THEN 'agentTemplate' ELSE coalesce(json_extract(w.graph_json,'$.workflowType'),'scenario') END AS kind,
              CASE WHEN w.id='%s' OR a.id IS NOT NULL THEN 'agent' ELSE 'ordinary' END AS type
            FROM workflows w LEFT JOIN agents a ON a.workflow_id=w.id WHERE w.deleted_ms IS NULL
            """.formatted(WorkflowDefaults.AGENT_TEMPLATE,WorkflowDefaults.AGENT_TEMPLATE));
    ResourceCatalog(Db db){
        this.db=db;
        db.tx(c->{
            exec(c,"""
                CREATE TABLE IF NOT EXISTS catalog_categories(
                  id TEXT PRIMARY KEY,kind TEXT NOT NULL,parent_id TEXT REFERENCES catalog_categories(id),
                  name TEXT NOT NULL,revision INTEGER NOT NULL DEFAULT 1)
                """);
            exec(c,"CREATE UNIQUE INDEX IF NOT EXISTS catalog_names ON catalog_categories(kind,coalesce(parent_id,''),lower(name))");
            exec(c,"CREATE INDEX IF NOT EXISTS catalog_parents ON catalog_categories(kind,parent_id)");
            exec(c,"""
                CREATE TABLE IF NOT EXISTS catalog_bindings(
                  kind TEXT NOT NULL,resource_id TEXT NOT NULL,category_id TEXT NOT NULL REFERENCES catalog_categories(id),
                  PRIMARY KEY(kind,resource_id))
                """);
            exec(c,"CREATE INDEX IF NOT EXISTS catalog_members ON catalog_bindings(category_id)");
            exec(c,"CREATE TABLE IF NOT EXISTS kb_scenes(id TEXT PRIMARY KEY,name TEXT NOT NULL COLLATE NOCASE UNIQUE,revision INTEGER NOT NULL DEFAULT 1)");
            exec(c,"""
                CREATE TABLE IF NOT EXISTS kb_library_scenes(library_id TEXT NOT NULL REFERENCES kb_libraries(id) ON DELETE CASCADE,
                  scene_id TEXT NOT NULL REFERENCES kb_scenes(id),PRIMARY KEY(library_id,scene_id))
                """);
            exec(c,"CREATE INDEX IF NOT EXISTS catalog_scenes ON kb_library_scenes(scene_id)");
            return null;
        });
    }
    @ExceptionHandler(ApiError.class) ResponseEntity<byte[]> error(ApiError e){return ApiSupport.json(e.status,J.obj("error",e.data()));}
    private static String resources(String kind){
        String sql=RESOURCES.get(kind);
        if(sql==null)throw ApiError.invalid("未知资源目录。");
        return "("+sql+")";
    }
    // 只读业务主键，避免在计数时解析工作流画布和 Agent 配置；已删除与悬空归属不参与计数。
    private static String activeIds(String kind){
        return switch(kind){
            case "agents"->"(SELECT id FROM agents)";
            case "workflows"->"(SELECT id FROM workflows WHERE deleted_ms IS NULL)";
            case "knowledge"->"(SELECT id FROM kb_libraries)";
            case "functions"->"(SELECT id FROM functions)";
            default->throw ApiError.invalid("未知资源目录。");
        };
    }
    // 每次读取按本次请求的权限过滤。只有资源 ID 被放入查询，不在客户端剔除或估计数量。
    private static void requireEdit(String kind,String id){
        if(!TeamAccess.allowed("edit",kind,id))
            throw new ApiError(403,"CATALOG_DENIED","权限已变化，未修改任何资源。请刷新目录。");
    }
    private static void requireKnowledge(String kind){
        if(!kind.equals("knowledge"))throw ApiError.invalid("只有知识库可设置管理场景。");
    }
    static String label(JsonNode b){
        String text=name(b.path("name"));
        if(Set.of("全部","未分类","未指定场景").contains(text))throw ApiError.invalid("请勿使用系统入口名称。");
        return text;
    }
    // 只回溯当前页涉及的祖先，避免将整棵树与所有资源作递归关联。
    private static String path(Connection c,String kind,String id)throws SQLException{
        var row=one(c,"""
            WITH RECURSIVE up(parent_id,path) AS (
              SELECT parent_id,name FROM catalog_categories WHERE id=? AND kind=?
              UNION ALL
              SELECT parent.parent_id,parent.name||' / '||up.path
                FROM up JOIN catalog_categories parent ON parent.id=up.parent_id
            ) SELECT path FROM up WHERE parent_id IS NULL
            """,id,kind);
        if(row==null)throw conflict("该分类已移除。");
        return id(row,"path");
    }
    /** 仅在定位或编辑时查完整路径及子树。宽分支按目标所在页打开，不必加载此前的兄弟。 */
    private static ObjectNode details(Connection c,String kind,String key)throws SQLException{
        var item=category(c,kind,key);
        var trail=all(c,"""
            WITH RECURSIVE chain(id,name,parent_id,depth) AS (
                SELECT id,name,parent_id,0 FROM catalog_categories WHERE kind=? AND id=?
                UNION ALL
                SELECT p.id,p.name,p.parent_id,a.depth+1 FROM chain a JOIN catalog_categories p ON p.id=a.parent_id
            )
            SELECT a.id,a.name,a.parent_id AS parentId,
                (SELECT count(*) FROM catalog_categories x WHERE x.kind=?
                     AND coalesce(x.parent_id,'')=coalesce(a.parent_id,'')
                     AND (x.name COLLATE NOCASE<a.name OR (x.name COLLATE NOCASE=a.name AND x.id<a.id))) AS rankBefore
            FROM chain a ORDER BY depth DESC
            """,kind,key,kind);
        var path=new StringJoiner(" / ");
        for(var n:trail){
            path.add(n.path("name").asText());
            var o=(ObjectNode)n;
            o.put("page",1+o.remove("rankBefore").asInt()/50);
        }
        var affected=all(c,"""
            WITH RECURSIVE subtree(id,revision) AS (
                SELECT id,revision FROM catalog_categories WHERE id=? AND kind=?
                UNION ALL
                SELECT child.id,child.revision FROM catalog_categories child JOIN subtree t ON child.parent_id=t.id
            )
            SELECT t.id,t.revision,r.id AS resource_id FROM subtree t
            LEFT JOIN catalog_bindings b ON b.category_id=t.id AND b.kind=?
            LEFT JOIN %s r ON r.id=b.resource_id
            ORDER BY t.id,b.resource_id
            """.formatted(activeIds(kind)),key,kind,kind);
        var visible=TeamAccess.visibleIds(kind);
        int direct=0,total=0;
        var groups=new HashSet<String>();
        for(var row:affected){
            String id=row.path("id").asText();
            groups.add(id);
            if(row.hasNonNull("resource_id")&&(visible==null||visible.contains(row.path("resource_id").asText()))){
                total++;if(key.equals(id))direct++;
            }
        }
        // 摘要绑定当时的整棵子树，能识别条数相同但成员已变的过期确认。
        return J.obj("id",key,"name",item.get("name"),"parentId",item.get("parent_id"),"revision",item.get("revision"),
            "path",path.toString(),"trail",trail,"directCount",direct,"resourceCount",total,"descendantCount",groups.size()-1,
            "impactKey",J.hash(J.arr(TeamAccess.scope(),path.toString(),affected)));
    }
    @GetMapping("/categories/{categoryId}") ResponseEntity<byte[]> detail(@PathVariable String kind,@PathVariable String categoryId){
        resources(kind);
        return ApiSupport.ok(db.read(c->details(c,kind,uuid(categoryId))));
    }
    // 路径分段按深度逆序取回，只回溯本页所需的祖先。避免每个搜索命中再发一次 SQL。
    private static void categoryPaths(Connection c,String kind,ArrayNode rows)throws SQLException{
        var keys=J.arr();
        for(var row:rows)if(row.hasNonNull("parentId"))keys.add(row.get("id"));
        var paths=new HashMap<String,StringJoiner>();
        if(!keys.isEmpty()){
            var parts=all(c,"""
                WITH RECURSIVE lineage(origin,parent_id,name,depth) AS (
                  SELECT x.id,x.parent_id,x.name,0 FROM catalog_categories x
                  WHERE x.kind=? AND x.id IN (SELECT value FROM json_each(?))
                  UNION ALL
                  SELECT l.origin,p.parent_id,p.name,l.depth+1 FROM lineage l
                  JOIN catalog_categories p ON p.id=l.parent_id WHERE p.kind=?
                ) SELECT origin,name FROM lineage ORDER BY depth DESC
                """,kind,J.json(keys),kind);
            for(var part:parts)paths.computeIfAbsent(id(part,"origin"),k->new StringJoiner(" / ")).add(id(part,"name"));
        }
        for(var row:rows)((ObjectNode)row).put("path",row.hasNonNull("parentId")
            ?paths.get(id(row,"id")).toString():id(row,"name"));
    }
    private static void categoryCounts(Connection c,String kind,ArrayNode rows,ObjectNode response,boolean counts)throws SQLException{
        if(!counts&&rows.isEmpty())return;
        var byId=new HashMap<String,ObjectNode>();
        for(var n:rows){
            var item=(ObjectNode)n;
            byId.put(id(item,"id"),item);
            item.put("directCount",0);
            if(counts)item.put("resourceCount",0);
        }
        // 先按可见范围聚合直属数，再只对当前页做子树汇总。筛选分类名称不改变全库与未分类数。
        String keys=J.json(byId.keySet());
        boolean mysql=Db.mysql(c);
        String binding=mysql?"catalog_resources b ON b.resource_kind=?":"catalog_bindings b ON b.kind=?";
        var q=new SqlQuery("SELECT b.category_id AS bucket,count(*) AS qty FROM "+activeIds(kind)+" r ");
        q.add((counts?"LEFT JOIN ":"JOIN ")+binding+" AND b.resource_id=r.id WHERE 1=1 ",mysql?MySqlCatalog.kind(kind):kind);
        TeamAccess.filter(q,kind,"r.id");
        if(!counts)q.add(" AND b.category_id IN (SELECT value FROM json_each(?))",keys);
        q.add(" GROUP BY b.category_id");
        if(!counts){
            for(var n:q.fetch(c))byId.get(id(n,"bucket")).put("directCount",n.path("qty").asLong());
            return;
        }
        String branches=mysql?"""
            SELECT ancestor_id,descendant_id FROM catalog_category_paths
            WHERE resource_kind=? AND ancestor_id IN (SELECT value FROM json_each(?))
            """:"""
            SELECT id,id FROM catalog_categories WHERE kind=? AND id IN (SELECT value FROM json_each(?))
            UNION ALL
            SELECT t.origin,x.id FROM branches t JOIN catalog_categories x ON x.parent_id=t.leaf WHERE x.kind=?
            """;
        q.prepend("WITH RECURSIVE totals AS (");
        q.add("), branches(origin,leaf) AS ("+branches+") ",mysql?MySqlCatalog.kind(kind):kind,keys);
        if(!mysql)q.bind(kind);
        q.add("""
            SELECT NULL AS origin,sum(CASE WHEN bucket IS NULL THEN qty ELSE 0 END) AS direct,sum(qty) AS total
            FROM totals
            UNION ALL
            SELECT t.origin,sum(CASE WHEN t.origin=t.leaf THEN n.qty ELSE 0 END),sum(n.qty)
            FROM branches t JOIN totals n ON n.bucket=t.leaf GROUP BY t.origin
            """);
        for(var n:q.fetch(c)){
            long direct=n.path("direct").asLong(),total=n.path("total").asLong();
            if(n.hasNonNull("origin"))byId.get(id(n,"origin")).put("directCount",direct).put("resourceCount",total);
            else response.put("totalCount",total).put("uncategorizedCount",direct);
        }
        response.put("canEdit",TeamAccess.allowed("edit",kind,null));
    }
    @GetMapping("/categories") ResponseEntity<byte[]> categories(@PathVariable String kind,@RequestParam Map<String,String> q){
        resources(kind);
        known(q,"q","parentId","page","size","browse","counts");
        boolean counts=switch(q.getOrDefault("counts","false")){
            case "true"->true;
            case "false"->false;
            default->throw ApiError.invalid("counts 须为 true 或 false。");
        };
        boolean browse="all".equals(q.get("browse"));
        String parent=q.getOrDefault("parentId",""),term=keyword(q.get("q"));
        int page=limit(q.get("page"),1,1000000),size=limit(q.get("size"),50,100);
        return ApiSupport.ok(db.read(c->{
            if(!parent.isEmpty())category(c,kind,parent);
            var rows=all(c,"""
                SELECT x.id,x.parent_id AS parentId,x.name,x.revision,
                    EXISTS(SELECT 1 FROM catalog_categories ch WHERE ch.kind=x.kind AND ch.parent_id=x.id) AS hasChildren
                FROM catalog_categories x WHERE kind=? AND
                (? OR ?='' AND coalesce(parent_id,'')=? OR ?<>'' AND instr(lower(name),lower(?))>0)
                ORDER BY name COLLATE NOCASE,id LIMIT ? OFFSET ?
                """,kind,browse&&term.isEmpty()?1:0,term,parent,term,term,size+1,(page-1)*size);
            boolean more=rows.size()>size;
            if(more)rows.remove(size);
            categoryPaths(c,kind,rows);
            var response=J.obj("items",rows,"more",more,"page",page);
            categoryCounts(c,kind,rows,response,counts);
            return response;
        }));
    }
    @RequestMapping(value={"/categories","/categories/{categoryId}"},method={RequestMethod.POST,RequestMethod.PUT,RequestMethod.DELETE})
    ResponseEntity<byte[]> edit(@PathVariable String kind,@PathVariable(required=false) String categoryId,HttpServletRequest r)throws IOException{
        resources(kind);
        boolean create="POST".equals(r.getMethod()),remove="DELETE".equals(r.getMethod());
        if(create!=(categoryId==null))throw ApiError.invalid("分类操作与路径不符。");
        var b=ApiSupport.body(r);
        return ApiSupport.json(create?201:200,db.tx(c->{
            String key=create?UUID.randomUUID().toString():uuid(categoryId);
            if(!create&&category(c,kind,key).path("revision").asLong()!=positive(b.path("revision")))throw conflict("分类已变化，请重新核对。");
            if(!create&&b.has("impactKey")&&!details(c,kind,key).path("impactKey").equals(b.get("impactKey")))
                throw new ApiError(409,"CATALOG_CHANGED","下级分类或资源归属已变化，请重新核对影响范围。");
            if(remove){
                if(one(c,"SELECT 1 FROM catalog_categories WHERE parent_id=? UNION ALL SELECT 1 FROM catalog_bindings WHERE category_id=? LIMIT 1",key,key)!=null)
                    throw conflict("请先移动直属资源和子分类，再删除空分类。");
                exec(c,"DELETE FROM catalog_categories WHERE id=?",key);
                return J.obj("deleted",true);
            }
            String value=label(b),parent=b.path("parentId").asText("");
            if(!parent.isEmpty()){
                parent=uuid(parent);
                category(c,kind,parent);
                if(one(c,"""
                    WITH RECURSIVE ancestors(id) AS (
                      SELECT ? UNION SELECT parent_id FROM catalog_categories JOIN ancestors a ON catalog_categories.id=a.id
                    ) SELECT 1 FROM ancestors WHERE id=?
                    """,parent,key)!=null)throw conflict("不能移到自身或下级分类。");
            }
            if(one(c,"SELECT 1 FROM catalog_categories WHERE kind=? AND coalesce(parent_id,'')=? AND lower(name)=lower(?) AND id<>?",kind,parent,value,key)!=null)
                throw conflict("同一层级已有此名称。");
            if(create)exec(c,"INSERT INTO catalog_categories(id,kind,parent_id,name) VALUES(?,?,nullif(?,''),?)",key,kind,parent,value);
            else exec(c,"UPDATE catalog_categories SET parent_id=nullif(?,''),name=?,revision=revision+1 WHERE id=?",parent,value,key);
            return category(c,kind,key).put("path",path(c,kind,key)).put("parentId",parent);
        }));
    }
    @PostMapping("/assign") ResponseEntity<byte[]> assign(@PathVariable String kind,HttpServletRequest r)throws IOException{
        String src=resources(kind);
        var b=ApiSupport.body(r);
        if(!b.path("items").isArray()||b.path("items").isEmpty()||!b.path("categoryId").isTextual())throw ApiError.invalid("请选择资源和归属。");
        String to=b.path("categoryId").asText();
        return ApiSupport.ok(db.tx(c->{
            if(!to.isEmpty())category(c,kind,to);
            var seen=new HashSet<String>();
            for(var item:b.path("items")){
                String key=uuid(id(item,"id"));
                requireEdit(kind,key);
                if(!seen.add(key)||!item.path("expected").isTextual())throw ApiError.invalid("资源重复或缺少原归属。");
                if(one(c,"SELECT 1 FROM "+src+" AS source_item WHERE id=?",key)==null)throw conflict("资源已移除，未改变归属。");
                var old=one(c,"SELECT category_id FROM catalog_bindings WHERE kind=? AND resource_id=?",kind,key);
                String current=old==null?"":id(old,"category_id");
                if(to.equals(current))continue;
                if(!current.equals(item.path("expected").asText()))throw conflict("归属已变化，整批未移动，请重新核对。");
                if(to.isEmpty())exec(c,"DELETE FROM catalog_bindings WHERE kind=? AND resource_id=?",kind,key);
                else exec(c,"INSERT INTO catalog_bindings VALUES(?,?,?) ON CONFLICT(kind,resource_id) DO UPDATE SET category_id=excluded.category_id",kind,key,to);
            }
            return J.obj("count",seen.size());
        }));
    }
    @GetMapping("/scenes") ResponseEntity<byte[]> scenes(@PathVariable String kind){
        requireKnowledge(kind);
        var visible=TeamAccess.visibleIds(kind);
        return ApiSupport.ok(db.read(c->J.obj("items",all(c,"""
            SELECT s.*,(SELECT count(*) FROM kb_library_scenes b WHERE b.scene_id=s.id
                AND (?=1 OR b.library_id IN (SELECT value FROM json_each(?)))) AS count
            FROM kb_scenes s ORDER BY name,id
            """,visible==null?1:0,visible==null?"[]":J.json(visible)))));
    }
    @RequestMapping(value={"/scenes","/scenes/{sceneId}"},method={RequestMethod.POST,RequestMethod.PUT,RequestMethod.DELETE})
    ResponseEntity<byte[]> changeScene(@PathVariable String kind,@PathVariable(required=false) String sceneId,HttpServletRequest r)throws IOException{
        requireKnowledge(kind);
        boolean create=r.getMethod().equals("POST");
        if(create!=(sceneId==null))throw ApiError.invalid("场景路径无效。");
        var b=ApiSupport.body(r);
        String key=create?UUID.randomUUID().toString():uuid(sceneId);
        return ApiSupport.json(create?201:200,db.tx(c->{
            if(!create&&one(c,"SELECT 1 FROM kb_scenes WHERE id=? AND revision=?",key,positive(b.path("revision")))==null)
                throw conflict("场景已被修改或删除。");
            if(r.getMethod().equals("DELETE")){
                if(one(c,"SELECT 1 FROM kb_library_scenes WHERE scene_id=?",key)!=null)throw conflict("请先解除关联的知识库。");
                exec(c,"DELETE FROM kb_scenes WHERE id=?",key);
                return J.obj("deleted",true);
            }
            var value=label(b);
            if(one(c,"SELECT 1 FROM kb_scenes WHERE name=? AND id<>?",value,key)!=null)throw conflict("已有同名场景。");
            if(create)exec(c,"INSERT INTO kb_scenes(id,name) VALUES(?,?)",key,value);
            else exec(c,"UPDATE kb_scenes SET name=?,revision=revision+1 WHERE id=?",value,key);
            return one(c,"SELECT * FROM kb_scenes WHERE id=?",key);
        }));
    }
    static Set<String> ids(JsonNode input){
        if(!input.isArray())throw ApiError.invalid("请选择有效的列表。");
        var ids=new TreeSet<String>();
        for(var n:input)ids.add(uuid(n.asText()));
        return ids;
    }
    @PutMapping("/items/{library}/scenes") ResponseEntity<byte[]> bind(@PathVariable String kind,@PathVariable String library,HttpServletRequest r)throws IOException{
        requireKnowledge(kind);
        String lib=uuid(library);
        requireEdit(kind,lib);
        var b=ApiSupport.body(r);var wanted=ids(b.path("scenes"));var expected=ids(b.path("expected"));
        return ApiSupport.ok(db.tx(c->{
            if(one(c,"SELECT 1 FROM kb_libraries WHERE id=?",lib)==null)throw conflict("知识库已失效。");
            var current=new TreeSet<String>();
            for(var n:all(c,"SELECT scene_id FROM kb_library_scenes WHERE library_id=?",lib))current.add(id(n,"scene_id"));
            if(!current.equals(wanted)){
                if(!current.equals(expected))throw conflict("关联场景已变化，请重新核对。");
                exec(c,"DELETE FROM kb_library_scenes WHERE library_id=?",lib);
                for(String key:wanted){
                    if(one(c,"SELECT 1 FROM kb_scenes WHERE id=?",key)==null)throw conflict("场景已失效，请重新选择。");
                    exec(c,"INSERT INTO kb_library_scenes VALUES(?,?)",lib,key);
                }
            }
            return J.obj("scenes",wanted);
        }));
    }
    private static String arguments(String input, SqlQuery query){
        var fields=input.split(",",-1);
        for(String field:fields)query.bind(uuid(field));
        return String.join(",",Collections.nCopies(fields.length,"?"));
    }
    // 仅查询已完成权限过滤的本页资源。空库和多场景分别保留 0 和有序的场景编号。
    private static void librarySummary(Connection c,ArrayNode rows)throws SQLException{
        var items=new LinkedHashMap<String,ObjectNode>();
        for(var n:rows){
            var item=(ObjectNode)n;
            item.set("tags",J.parse(item.remove("savedTags").asText()));
            item.put("chunkCount",0).putArray("scenes");
            items.put(id(n,"id"),item);
        }
        String wanted=" WHERE library_id IN ("+String.join(",",Collections.nCopies(items.size(),"?"))+")";
        Object[] ids=items.keySet().toArray();
        for(var x:all(c,"SELECT library_id,COUNT(*) AS n FROM kb_chunks"+wanted+" GROUP BY library_id",ids))
            items.get(id(x,"library_id")).set("chunkCount",x.get("n"));
        for(var x:all(c,"SELECT library_id,scene_id FROM kb_library_scenes"+wanted+" ORDER BY library_id,scene_id",ids))
            ((ArrayNode)items.get(id(x,"library_id")).get("scenes")).add(x.get("scene_id"));
    }
    private static Map<String,String> itemPaths(Connection c,String kind,ArrayNode rows)throws SQLException{
        var keys=new LinkedHashSet<String>();
        for(var n:rows)if(!id(n,"categoryId").isEmpty())keys.add(id(n,"categoryId"));
        var paths=new HashMap<String,String>();
        paths.put("","未分类");
        if(!keys.isEmpty()){
            var cats=all(c,"SELECT id,parent_id AS parentId,name FROM catalog_categories WHERE kind=? AND id IN (SELECT value FROM json_each(?))",kind,J.json(keys));
            categoryPaths(c,kind,cats);
            for(var n:cats)paths.put(id(n,"id"),id(n,"path"));
        }
        return paths;
    }
    @GetMapping("/items") ResponseEntity<byte[]> items(@PathVariable String kind,@RequestParam Map<String,String> q){
        known(q,"q","page","size","category","sort","type","kind","scene","ids","snapshot","published","exclude","tag","cards");
        String src=resources(kind),term=keyword(q.get("q")),category=q.getOrDefault("category","");
        int page=limit(q.get("page"),1,1000000),size=limit(q.get("size"),50,100);
        if(kind.equals("workflows")&&"general".equals(q.get("kind")))db.tx(c->{GeneralWorkflows.ensure(c);return null;});
        String sort=switch(q.getOrDefault("sort","name")){
            case "id"->"r.id";
            case "updated"->kind.equals("functions")?"r.name COLLATE NOCASE,r.id":"r.updated DESC,r.id DESC";
            case "name"->"r.name COLLATE NOCASE,r.id";
            default->throw ApiError.invalid("排序方式无效。");
        };
        return ApiSupport.ok(db.read(c->{
            var s=new SqlQuery(" FROM "+src+" r LEFT JOIN catalog_bindings b ON b.kind=? AND b.resource_id=r.id WHERE 1=1 ");
            s.bind(kind);
            var visible=TeamAccess.visibleIds(kind);
            if(visible!=null)s.add(" AND r.id IN (SELECT value FROM json_each(?))",J.json(visible));
            if(!term.isEmpty()){
                s.add(" AND (instr(lower(r.name),lower(?))>0 OR r.id=lower(?)",term,term);
                if(kind.equals("knowledge"))s.add(" OR EXISTS(SELECT 1 FROM json_each(r.savedTags) WHERE instr(lower(value),lower(?))>0)",term);
                s.add(")");
            }
            if(q.containsKey("ids"))s.add(" AND r.id IN ("+arguments(q.get("ids"),s)+")");
            if(category.equals("none"))s.add(" AND b.category_id IS NULL");
            else if(!category.isEmpty()){
                category(c,kind,category);
                if(mysql(c))s.add(" AND b.category_id IN (SELECT descendant_id FROM catalog_category_paths WHERE resource_kind=? AND ancestor_id=?)",MySqlCatalog.kind(kind),category);
                else s.add("""
                    AND b.category_id IN (WITH RECURSIVE subtree(id) AS (
                      SELECT ? UNION ALL SELECT child.id FROM subtree JOIN catalog_categories child ON child.parent_id=subtree.id WHERE child.kind=?
                    ) SELECT id FROM subtree)
                    """,category,kind);
            }
            if(kind.equals("workflows")){
                if(q.containsKey("exclude"))s.add(" AND r.id<>? AND r.kind<>'agentTemplate'",uuid(q.get("exclude")));
                s.filter("r.type",q.get("type"));
                switch(q.getOrDefault("kind","")){
                    case "" -> {}
                    case "scenario" -> s.add(" AND r.kind<>'general'");
                    case "main" -> s.add(" AND r.agentId IS NOT NULL");
                    case "business" -> s.add(" AND r.type='ordinary' AND r.kind='scenario'");
                    case "sample" -> s.add(" AND r.sourceScene IS NOT NULL");
                    case "agentTemplate","general" -> s.filter("r.kind",q.get("kind"));
                    default -> throw ApiError.invalid("工作流用途无效。");
                }
            }
            if(kind.equals("functions")&&"true".equals(q.get("published")))s.add(" AND r.latestVersion>0");
            String tag=keyword(q.get("tag"));
            if(!tag.isEmpty()){
                requireKnowledge(kind);
                s.add(" AND EXISTS(SELECT 1 FROM json_each(r.savedTags) WHERE lower(value)=lower(?))",tag);
            }
            String scene=q.getOrDefault("scene","");
            if(!scene.isEmpty()){
                requireKnowledge(kind);
                if("none".equals(scene))s.add(" AND NOT EXISTS(SELECT 1 FROM kb_library_scenes WHERE library_id=r.id)");
                else s.add(" AND r.id IN (SELECT library_id FROM kb_library_scenes WHERE scene_id IN ("+arguments(scene,s)+"))");
            }
            String token=q.get("snapshot");
            List<String> frozen=null;
            int total;
            if(token!=null){
                var parameters=new TreeMap<>(q);
                parameters.remove("snapshot");parameters.remove("page");
                String query=J.hash(J.arr(TeamAccess.scope(),J.tree(parameters)));
                long revision=visibility(c,kind);
                if("start".equals(token)){
                    var keys=new ArrayList<String>();
                    long weight=0;
                    try(var st=statement(c,"SELECT r.id"+s.sql()+" ORDER BY "+sort,s.parameters());var rs=st.executeQuery()){
                        while(rs.next()){
                            String key=rs.getString(1);
                            // 另计 String、数组和引用开销，单次过大的搜索也不能挤占整个 JVM。
                            weight+=64L+key.length()*2L;
                            if(weight>SNAPSHOT_BUDGET)throw new ApiError(422,"CATALOG_TOO_LARGE","匹配范围过大，请增加分类或关键词筛选后再查询。");
                            keys.add(key);
                        }
                    }
                    frozen=keys;
                    token=remember(kind,query,revision,keys,weight);
                }else{
                    var saved=recover(token,kind,query);
                    frozen=saved.ids();
                    // 权限修订在 query 内。MySQL 删除和可见性修订同事务提交，新增/改名/移动不改变快照顺序。
                    if(!mysql(c)||saved.visibility()!=revision){
                        if(one(c,"SELECT 1 FROM json_each(?) f WHERE NOT EXISTS(SELECT 1 FROM "+activeIds(kind)+" x WHERE x.id=f.value) LIMIT 1",J.json(frozen))!=null)
                            throw expired();
                    }
                }
                total=frozen.size();
            }else total=one(c,"SELECT count(*) AS n"+s.sql(),s.parameters()).path("n").asInt();
            int pages=(total+size-1)/size,actual=Math.min(page,Math.max(1,pages)),start=(actual-1)*size;
            if(frozen!=null){
                s=new SqlQuery(" FROM json_each(?) ord JOIN "+src+" r ON r.id=ord.value LEFT JOIN catalog_bindings b ON b.kind=? AND b.resource_id=r.id WHERE 1=1 ");
                s.bind(J.json(frozen.subList(start,Math.min(total,start+size))));
                s.bind(kind);
                s.add(" ORDER BY ord.key");
            }else s.add(" ORDER BY "+sort+" LIMIT ? OFFSET ?",size,start);
            var data=all(c,"SELECT r.*,coalesce(b.category_id,'') AS categoryId"+s.sql(),s.parameters());
            if(frozen!=null&&data.size()!=Math.min(size,total-start))throw expired();
            if(visible!=null)for(var r:data)if(!visible.contains(id(r,"id")))throw expired();
            if(kind.equals("workflows")&&"true".equals(q.get("cards")))Workflows.addCardDetails(c,data);
            var paths=itemPaths(c,kind,data);
            for(var n:data){
                if(n.hasNonNull("agentId")&&!TeamAccess.allowed("view","agents",id(n,"agentId")))
                    ((ObjectNode)n).remove(List.of("agentId","agentName"));
                String key=id(n,"categoryId");
                if(!paths.containsKey(key))throw conflict("该分类已移除。");
                ((ObjectNode)n).put("path",paths.get(key));
            }
            if(kind.equals("knowledge")&&!data.isEmpty())librarySummary(c,data);
            String path=category.isEmpty()?"全部":category.equals("none")?"未分类":
                path(c,kind,category);
            return J.obj("items",data,"snapshot",token,"categoryPath",path,"page",actual,"size",size,"pages",pages,"total",total);
        }));
    }
}

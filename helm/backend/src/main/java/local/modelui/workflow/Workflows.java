package local.modelui.workflow;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.Map;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.core.Reply;
import local.modelui.core.WorkflowDefaults;
import local.modelui.persistence.Db;
import local.modelui.resources.catalog.CatalogBindings;

import static local.modelui.core.Checks.cursor;
import static local.modelui.core.Checks.decoded;
import static local.modelui.core.Checks.fields;
import static local.modelui.core.Checks.id;
import static local.modelui.core.Checks.keyword;
import static local.modelui.core.Checks.known;
import static local.modelui.core.Checks.limit;
import static local.modelui.core.Checks.name;
import static local.modelui.core.Checks.position;
import static local.modelui.core.Checks.positive;
import static local.modelui.persistence.Db.all;
import static local.modelui.persistence.Db.exec;
import static local.modelui.persistence.Db.now;
import static local.modelui.persistence.Db.one;

public final class Workflows {
    final Db db;
    public Workflows(Db db){this.db=db;}
    static ApiError missing(){return new ApiError(404,"WORKFLOW_NOT_FOUND","工作流不存在或已删除。");}
    public static ApiError stale(){return new ApiError(409,"WORKFLOW_CONFLICT","工作流已有更新，请载入最新版本或将修改另存为副本。");}
    public static ObjectNode current(Connection c,String id)throws SQLException{
        ObjectNode row=one(c,"SELECT * FROM workflows WHERE id=? AND deleted_ms IS NULL",id);
        if(row==null)throw missing();return row;
    }

    /** 保存内置图或生成的主图。调用方在同一事务内读取现有图并校验修订号，内容未变时保留原修订。 */
    public static void saveGenerated(Connection c, String id, ObjectNode graph, ObjectNode existing) throws SQLException {
        String hash = J.hash(graph);
        String name = graph.path("name").asText();
        long at = now();
        if (existing == null) {
            exec(c, "INSERT INTO workflows(id,name,revision,graph_json,graph_hash,create_hash,created_ms,updated_ms) VALUES(?,?,1,?,?,?,?,?)",
                    id, name, graph, hash, hash, at, at);
        } else if (!hash.equals(existing.path("graph_hash").asText())) {
            exec(c, "UPDATE workflows SET name=?,graph_json=?,graph_hash=?,updated_ms=?,revision=revision+1 WHERE id=?",
                    name, graph, hash, at, id);
        }
    }

    static ObjectNode header(JsonNode r){
        ObjectNode head=J.obj("id",r.get("id"),"name",r.get("name"),"revision",r.get("revision"),"createdAt",Checks.stamp(r,"created_ms"),"updatedAt",Checks.stamp(r,"updated_ms"));
        JsonNode graph=decoded(r,"graph_json");
        if(GeneralWorkflows.isGeneral(graph))head.put("kind","general").set("outputKey",graph.get("outputKey"));
        return head;
    }
    public static ObjectNode definition(JsonNode r){ObjectNode h=header(r);h.set("graph",decoded(r,"graph_json"));return h;}
    static ObjectNode draft(JsonNode raw){
        String label=name(raw.path("name"));
        ObjectNode graph=GraphOps.draft(raw).put("name",label);
        if(GeneralWorkflows.isGeneral(graph))GeneralWorkflows.checkDraft(graph);
        return graph;
    }
    private static String editorScope(){
        return TeamAccess.current()==null?"local":J.hash(J.arr("workflow-editor",TeamAccess.scope()));
    }
    public JsonNode get(String id){
        ObjectNode item=db.read(c->definition(current(c,id)));
        if(TeamAccess.current()!=null)item.put("editorScope",editorScope());
        return item;
    }
    // 页面打开后，同一浏览器可能已切换成员。即使新成员也有编辑权，不得代旧成员写入。
    // 范围标记只约束本次编辑，不授予权限，旧客户端仍按原有会话和资源授权校验。
    private static JsonNode checkEditor(JsonNode raw){
        if(!raw.has("editorScope"))return raw;
        if(!editorScope().equals(raw.path("editorScope").textValue()))
            throw new ApiError(403,"WORKFLOW_EDITOR_CHANGED","画布所属成员或权限已变化，请重新载入。");
        return ((ObjectNode)raw).deepCopy().without("editorScope");
    }
    public JsonNode list(Map<String,String> q){
        known(q,"q","limit","cursor","kind","type");
        String type=q.getOrDefault("type","");
        if(!type.isEmpty()&&!type.equals("agent")&&!type.equals("ordinary"))
            throw ApiError.invalid("请选择 Agent 工作流或普通工作流。");
        String kind=q.getOrDefault("kind","");
        if(!java.util.Set.of("","general","scenario","main","business","sample","agentTemplate").contains(kind))
            throw ApiError.invalid("工作流用途无效。");
        String term=keyword(q.get("q"));int size=limit(q.get("limit"),30,100);JsonNode mark=position(q.get("cursor"),2);
        if("general".equals(kind))return db.tx(c->{
            GeneralWorkflows.ensure(c);
            return list(c,kind,type,term,size,mark);
        });
        return db.read(c->list(c,kind,type,term,size,mark));
    }
    private static ObjectNode list(Connection c,String kind,String type,String term,int size,JsonNode mark)throws SQLException{
        // 先确定这一页的画布，避免为整库读取图正文和运行记录。
        String usage=switch(kind){
            case "general" -> " AND json_extract(w.graph_json,'$.workflowType')='general' ";
            case "scenario" -> " AND coalesce(json_extract(w.graph_json,'$.workflowType'),'scenario')<>'general' ";
            case "main" -> " AND a.id IS NOT NULL ";
            case "business" -> " AND a.id IS NULL AND w.id<>'"+WorkflowDefaults.AGENT_TEMPLATE+"' AND coalesce(json_extract(w.graph_json,'$.workflowType'),'scenario')='scenario' ";
            case "sample" -> " AND json_extract(w.graph_json,'$.sourceScene') IS NOT NULL ";
            case "agentTemplate" -> " AND w.id='"+WorkflowDefaults.AGENT_TEMPLATE+"' ";
            default -> "";
        };
        ArrayNode rows=all(c,"""
                WITH page AS (
                """+CARD_FIELDS+"""
                   WHERE w.deleted_ms IS NULL
                """+TeamAccess.restricted("workflows","w.id")+usage+"""
                     AND (instr(lower(w.name),lower(?))>0 OR w.id=lower(?))
                     AND (?='' OR (?='agent')=(a.id IS NOT NULL OR w.id=?))
                     AND (w.updated_ms,w.id)<(?,?)
                   ORDER BY w.updated_ms DESC,w.id DESC LIMIT ?
                )
                """+CARD_STATUS,term,term,type,type,WorkflowDefaults.AGENT_TEMPLATE,mark==null?Long.MAX_VALUE:mark.get(0).asLong(),
                mark==null?"":mark.get(1).asText(),size+1);
        String next=null;
        if(rows.size()>size){rows.remove(size);var end=rows.get(size-1);next=cursor(end.get("updated_ms"),end.get("id"));}
        var out=J.arr();
        for(var r:rows)out.add(card(r));
        return J.obj("items",out,"nextCursor",next);
    }

    private static final String CARD_FIELDS="""
                   SELECT w.id,w.name,w.revision,w.created_ms,w.updated_ms,a.id AS agent_owner,
                       json_extract(w.graph_json,'$.workflowType') AS purpose,json_extract(w.graph_json,'$.sourceScene') AS source_scene,
                       json_extract(w.graph_json,'$.outputKey') AS output_key,
                       json_array_length(w.graph_json,'$.nodes') AS nodes,
                       json_array_length(w.graph_json,'$.edges') AS edges
                   FROM workflows w LEFT JOIN agents a ON a.workflow_id=w.id
                """;
    private static final String CARD_STATUS="""
                SELECT p.*, cur.id AS cid, cur.status AS cstatus, cur.created_ms AS ctime,
                       recent.id AS rid,recent.status AS rstatus,recent.created_ms AS rtime,
                       recent.workflow_revision AS rrevision,
                       EXISTS(SELECT 1 FROM run_events e WHERE e.run_id=cur.id AND e.kind='node.degraded') AS degraded
                FROM page p
                LEFT JOIN runs cur ON cur.id=(SELECT id FROM runs WHERE workflow_id=p.id AND workflow_revision=p.revision
                    ORDER BY created_ms DESC,id DESC LIMIT 1)
                LEFT JOIN runs recent ON recent.id=(SELECT id FROM runs WHERE workflow_id=p.id
                    ORDER BY created_ms DESC,id DESC LIMIT 1)
                ORDER BY p.updated_ms DESC,p.id DESC
                """;

    private static ObjectNode card(JsonNode r){
        boolean template=WorkflowDefaults.AGENT_TEMPLATE.equals(id(r,"id"));
        var h=J.obj("id",r.get("id"),"name",r.get("name"),"revision",r.get("revision"),
                "createdAt",Checks.stamp(r,"created_ms"),"updatedAt",Checks.stamp(r,"updated_ms"),
                "nodeCount",r.get("nodes"),"edgeCount",r.get("edges"),
                "type",template||r.hasNonNull("agent_owner")?"agent":"ordinary",
                "lastRunStatus",r.get("cstatus"));
        if(template)h.put("kind","agentTemplate");
        if(r.hasNonNull("source_scene"))h.set("sourceScene",r.get("source_scene"));
        if("general".equals(id(r,"purpose")))h.put("kind","general").set("outputKey",r.get("output_key"));
        if(r.hasNonNull("agent_owner"))h.set("agentId",r.get("agent_owner"));
        if(r.hasNonNull("cid"))h.set("currentRun",J.obj("runId",r.get("cid"),"status",r.get("cstatus"),
                "workflowRevision",r.get("revision"),"createdAt",Checks.stamp(r,"ctime"),"degraded",r.path("degraded").asInt()>0));
        if(r.hasNonNull("rid"))h.set("latestRun",J.obj("runId",r.get("rid"),"status",r.get("rstatus"),
                "workflowRevision",r.get("rrevision"),"createdAt",Checks.stamp(r,"rtime")));
        return h;
    }

    /** 目录先定序分页，再一次补齐本页修订和运行证据。 */
    public static void addCardDetails(Connection c,ArrayNode page)throws SQLException{
        if(page.isEmpty())return;
        var ids=J.arr();
        var byId=new java.util.HashMap<String,ObjectNode>();
        for(var record:page){
            ids.add(record.get("id"));
            byId.put(id(record,"id"),(ObjectNode)record);
        }
        var rows=all(c,"WITH page AS ("+CARD_FIELDS+
                " WHERE w.id IN (SELECT value FROM json_each(?)) AND w.deleted_ms IS NULL) "+CARD_STATUS,ids);
        for(var r:rows)byId.get(id(r,"id")).setAll(card(r));
    }

    // 保留工作流编辑接口原有的绑定冲突错误码，与修订号冲突分开。
    private static ApiError bindingConflict(String message) {
        return new ApiError(409, "AGENT_CONFLICT", message);
    }

    static void checkBindings(Connection c,String key)throws SQLException{
        var reference=one(c,"""
            SELECT json_extract(a.config,'$.name') AS name,'Agent' AS owner
            FROM agents a,json_each(a.config,'$.flows') f
            WHERE json_extract(f.value,'$.workflowId')=?
            UNION ALL
            SELECT w.name,'工作流' AS owner FROM workflows w,json_each(w.graph_json,'$.nodes') n
            WHERE w.deleted_ms IS NULL AND w.id<>? AND json_extract(n.value,'$.type')='flowSlot'
              AND json_extract(n.value,'$.config.workflowId')=? LIMIT 1
            """,key,key,key);
        if(reference!=null)throw bindingConflict(reference.path("owner").asText()+"「"+reference.path("name").asText()
                +"」仍在使用此工作流。请先替换或解除引用，历史运行不受影响。");
    }
    public Reply create(String key,JsonNode raw){
        var body=checkEditor(raw);
        if(body.has("categoryId"))fields(body,"graph","categoryId");else fields(body,"graph");
        var graph=draft(body.path("graph"));var hash=J.hash(graph);
        var createHash=body.path("categoryId").asText("").isEmpty()?hash:J.hash(J.arr(graph,body.get("categoryId")));
        return db.tx(c->{
            TeamAccess.checkRevision(c,TeamAccess.current());
            var old=one(c,"SELECT * FROM workflows WHERE id=?",key);
            if(old!=null){
                if(!createHash.equals(id(old,"create_hash")))throw new ApiError(409,"IDEMPOTENCY_CONFLICT","此创建编号对应另一份画布。");
                if(old.hasNonNull("deleted_ms"))throw missing();
                return new Reply(200,definition(old));
            }
            if(GeneralWorkflows.builtIn(key))throw ApiError.invalid("该工作流编号由内置通用工作流使用。");
            long at=now();
            exec(c,"INSERT INTO workflows(id,name,revision,graph_json,graph_hash,create_hash,created_ms,updated_ms) VALUES(?,?,1,?,?,?,?,?)",
                key,id(graph,"name"),J.json(graph),hash,createHash,at,at);
            CatalogBindings.onCreate(c,"workflows",key,body);
            return new Reply(201,definition(current(c,key)));
        });
    }
    public JsonNode edit(String method,String key,JsonNode raw){
        var body=method.equals("PUT")?checkEditor(raw):raw;
        boolean delete=method.equals("DELETE"),rename=method.equals("PATCH");
        if(delete)fields(body,"revision");else fields(body,"revision",rename?"name":"graph");
        long rev=positive(body.path("revision"));
        ObjectNode changed=method.equals("PUT")?draft(body.path("graph")):null;
        String label=rename?name(body.path("name")):null;
        return db.tx(c->{
            TeamAccess.checkRevision(c,TeamAccess.current());
            ObjectNode old=current(c,key);if(old.path("revision").asLong()!=rev)throw stale();long at=now();
            ObjectNode oldGraph=(ObjectNode)decoded(old,"graph_json");
            boolean general=GeneralWorkflows.isGeneral(oldGraph);
            if(delete && (key.equals(WorkflowDefaults.AGENT_TEMPLATE)||one(c,"SELECT 1 FROM agents WHERE workflow_id=?",key)!=null))
                throw bindingConflict("公共模板和 Agent 主图仍被配置引用。");
            if(delete && general && (GeneralWorkflows.builtIn(key)||GeneralWorkflows.bound(c,key)))
                throw bindingConflict("内置或已被 Agent 启用的通用工作流无法删除。");
            if(delete)checkBindings(c,key);
            if(delete){
                exec(c,"DELETE FROM catalog_bindings WHERE kind='workflows' AND resource_id=?",key);
                exec(c,"UPDATE workflows SET deleted_ms=?,updated_ms=?,revision=revision+1 WHERE id=?",at,at,key);return J.obj("id",key,"deleted",true);}
            if(changed!=null&&GeneralWorkflows.isGeneral(changed)!=general)
                throw ApiError.invalid("工作流类型在创建后固定，请新建对应类型的工作流。");
            if(general&&changed!=null&&!changed.path("outputKey").equals(oldGraph.path("outputKey"))
                    && (GeneralWorkflows.builtIn(key)||GeneralWorkflows.bound(c,key)))
                throw bindingConflict("内置或已启用的前置工作流需要保留现有系统变量名。");
            ObjectNode graph=changed!=null?changed:oldGraph.deepCopy().put("name",label);
            if(changed!=null)GeneralWorkflows.checkManagedPrefix(c,key,graph);
            String hash=J.hash(graph);if(hash.equals(J.hash(decoded(old,"graph_json"))))return definition(old);
            exec(c,"UPDATE workflows SET name=?,graph_json=?,graph_hash=?,revision=revision+1,updated_ms=? WHERE id=?",id(graph,"name"),J.json(graph),hash,at,key);
            return definition(current(c,key));
        });
    }
}

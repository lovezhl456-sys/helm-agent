package local.modelui.quality.data;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import local.modelui.core.ApiError;
import local.modelui.core.J;

/** 候选与回归的错误响应、版本摘要和持久化记录。 */
public final class RecoveryData {
    private RecoveryData() {}

    public static ObjectNode candidate(Connection c, String id) throws SQLException {
        return QualityStore.require(c, "changes", id);
    }

    public static ObjectNode node(JsonNode graph, String id) {
        return find(graph.path("nodes"), id);
    }

    public static ObjectNode find(JsonNode items, String id) {
        for (var entry : items) {
            if (entry.path("id").asText().equals(id)) return (ObjectNode) entry;
        }
        return null;
    }

    public static JsonNode toolDefinition(JsonNode pin, String name) {
        for (JsonNode tool : pin.path("tools")) {
            if (name.equals(tool.path("name").asText())) return tool;
        }
        return null;
    }

    public static ApiError invalidChange() {
        return new ApiError(422, "CHANGE_INVALID", "修改范围不受支持，或源节点与变更类型不匹配。");
    }

    /** 无形参的 MCP 工具可以省略 properties。只补齐副本，确保冻结的定义和摘要不受影响。 */
    public static ObjectNode toolInputShape(JsonNode schema) {
        if (!"object".equals(schema.path("type").asText())) throw invalidChange();
        ObjectNode shape = schema.deepCopy();
        if (!shape.has("properties")) shape.putObject("properties");
        return shape;
    }

    public static boolean toolSucceeded(JsonNode result) {
        return result.path("content").isArray() && (!result.has("isError")
                || result.path("isError").isBoolean() && !result.path("isError").asBoolean());
    }

    public static void requireContent(ObjectNode request){
        if(request.path("contentExpired").asBoolean())
            throw new ApiError(409,"EVIDENCE_EXPIRED","请求原文已过保存期，无法回归。请选择仍有原始证据的请求。");
    }

    public static boolean same(JsonNode row,JsonNode query,String k){
        String search=query.path(k).asText("");
        return search.isBlank()||row.path(k).asText().equals(search);
    }
    public static ObjectNode resource(Connection c,String table,ObjectNode b,String idKey)throws SQLException {
        var row=QualityStore.require(c,table,required(b,idKey));
        if(!same(row,b,"agentId"))throw missing();
        return row;
    }
    public static ApiError missing(){return new ApiError(404,"RESOURCE_NOT_FOUND","关联资源不存在。");}
    public static ApiError conflict(String msg){return new ApiError(409,"REVISION_CONFLICT",msg);}
    public static ApiError stale(){return new ApiError(409,"SOURCE_CHANGED","源对象或稳定版本已经变化，请核对修复范围。");}
    public static ApiError blocked(String msg){return new ApiError(409,"GATE_BLOCKED",msg);}
    public static String required(JsonNode obj,String key){
        JsonNode v=obj.path(key);
        if(!v.isTextual() || v.asText().isBlank())throw ApiError.invalid("缺少 "+key+"。").at(key);
        return v.asText();
    }
    public static ObjectNode error(Exception ex){
        return ex instanceof ApiError e ? e.data() : J.obj("code","RECOVERY_ERROR","message","处理任务失败，请核对输入与运行记录。");
    }
    public static JsonNode section(JsonNode policy,String key){
        return policy.has(key)? policy.path(key):policy.path("sections").path(key);
    }
    public static ObjectNode entity(String agent,String field,String parent,String state) {
        String id=QualityStore.id();
        return J.obj("id",id,field,id,"agentId",agent,"parentId",parent,"status",state);
    }
    public static String digest(JsonNode obj){return "sha256:"+J.hash(obj);}
}

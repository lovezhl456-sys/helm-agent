package local.modelui.quality.data;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.security.MessageDigest;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HexFormat;
import java.util.List;
import java.util.UUID;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import local.modelui.persistence.MySqlLeases;

/** 质量台账的文档与检索列同一事务写入。表名只取内部静态标识。 */
public final class QualityStore {
    private QualityStore(){}
    public static String id(){return UUID.randomUUID().toString();}
    public static String md5(JsonNode input) {
        try{
            byte[] canonical=J.canonical(input);
            return HexFormat.of().formatHex(MessageDigest.getInstance("MD5").digest(canonical));
        }catch(Exception e){throw ApiError.invalid("调用入参无法规范化。");}
    }
    public static String table(String key){
        if(!key.matches("[a-z][a-z_]{0,48}"))throw new IllegalArgumentException("数据表名称无效");
        return "quality_"+key;
    }
    public static ObjectNode get(Connection c,String name,String id)throws SQLException{
        var r=Db.one(c,"SELECT doc FROM "+table(name)+" WHERE id=?",id);
        return r==null?null:(ObjectNode)Checks.decoded(r,"doc");
    }
    public static ObjectNode require(Connection c,String name,String id)throws SQLException{
        var o=get(c,name,id);
        if(o==null)throw new ApiError(404,"QUALITY_NOT_FOUND","找不到对应的记录。");
        return o;
    }
    public static void check(ObjectNode row,ObjectNode b){
        long rev=row==null?0:row.path("revision").asLong();
        var expected=b.path("expectedRevision");
        if(!expected.isIntegralNumber()||!expected.canConvertToLong()||rev!=expected.longValue())
            throw new ApiError(409,"REVISION_CONFLICT","记录已更新，请刷新后核对差异。").detail("currentRevision",J.tree(rev));
    }
    public static ObjectNode save(Connection c,String name,ObjectNode value)throws SQLException{
        String id=value.path("id").asText("");
        if(id.isBlank())id=id();
        String agent=value.path("agentId").asText("");
        if(agent.isBlank())throw ApiError.invalid("缺少 Agent 编号。");
        long now=Db.now();
        String tab=table(name);
        var previous=Db.one(c,"SELECT agent_id,created_ms,revision FROM "+tab+" WHERE id=?",id);
        long created=now,rev=1;
        if(previous!=null){
            if(!agent.equals(previous.path("agent_id").asText()))throw new ApiError(409,"AGENT_CONFLICT","记录所属 Agent 不一致。");
            created=previous.path("created_ms").asLong();rev=previous.path("revision").asLong()+1;
        }
        value.put("id",id).put("createdAt",Db.stamp(created)).put("updatedAt",Db.stamp(now)).put("revision",rev);
        String state=value.path("status").asText("active"),parent=value.path("parentId").asText(null);
        if(previous==null)Db.exec(c,"INSERT INTO "+tab+"(id,agent_id,parent_id,state,revision,created_ms,updated_ms,doc) VALUES(?,?,?,?,?,?,?,?)",
            id,agent,parent,state,rev,created,now,J.json(value));
        else if(Db.exec(c,"UPDATE "+tab+" SET parent_id=?,state=?,revision=?,updated_ms=?,doc=? WHERE id=? AND revision=?",
            parent,state,rev,now,J.json(value),id,rev-1)!=1)throw new ApiError(409,"REVISION_CONFLICT","质量记录已变化。");
        if(Db.mysql(c))MySqlLeases.project(c,name,value);
        EvidenceChanges.changed(name, value);
        return value;
    }
    public static ArrayNode list(Connection c,String name,String agent,String parent)throws SQLException{
        String sql="SELECT doc FROM "+table(name)+" WHERE 1=1";
        var args=new ArrayList<String>();
        if(agent!=null){sql+=" AND agent_id=?";args.add(agent);}
        if(parent!=null){sql+=" AND parent_id=?";args.add(parent);}
        var out=J.arr();
        for(var row:Db.all(c,sql+" ORDER BY created_ms,rowid",args.toArray()))out.add(Checks.decoded(row,"doc"));
        return out;
    }
    public static ObjectNode page(ArrayNode items,ObjectNode b){
        int limit=b.path("limit").asInt(30);
        if(limit<1||limit>100)throw ApiError.invalid("每页数量须为 1 至 100。");
        ObjectNode criteria=b.deepCopy();
        criteria.remove(List.of("limit","cursor","_key","_actor","_source"));
        String hash=J.hash(criteria);
        String cursor=b.path("cursor").asText("");
        int start=0;
        if(!cursor.isBlank()){
            try{
                String[] parts=new String(Base64.getUrlDecoder().decode(cursor),java.nio.charset.StandardCharsets.UTF_8).split(":",2);
                if(!hash.equals(parts[0]))throw new IllegalArgumentException();
                while(start<items.size()&&!parts[1].equals(key(items.get(start))))start++;
                if(start==items.size())throw new IllegalArgumentException();
                start++;
            }catch(RuntimeException bad){throw ApiError.invalid("分页已失效，请从第一页重新查询。");}
        }
        ArrayNode result=J.arr();
        for(int i=start;i<Math.min(items.size(),start+limit);i++)result.add(items.get(i));
        String next=start+limit<items.size()?Base64.getUrlEncoder().withoutPadding().encodeToString((hash+":"+key(items.get(start+limit-1))).getBytes(java.nio.charset.StandardCharsets.UTF_8)):null;
        return J.obj("items",result,"nextCursor",next);
    }
    private static String key(JsonNode v){return v.hasNonNull("id")?v.path("id").asText():J.hash(v);}
}

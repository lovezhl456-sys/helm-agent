package local.modelui.resources.history;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.UUID;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import org.springframework.stereotype.Component;

import static local.modelui.persistence.Db.exec;
import static local.modelui.persistence.Db.now;
import static local.modelui.persistence.Db.one;
import static local.modelui.persistence.Db.stamp;

/** 证据只保留服务端生成的摘要。修订、发布版本或目标环境变化后，不沿用历史成功状态。 */
@Component
public final class ResourceEvidence {
    private static final String ENVIRONMENT=System.getenv().getOrDefault("MODEL_UI_ENVIRONMENT","local");
    ResourceEvidence(Db db){
        db.tx(c->{
            exec(c,"""
                CREATE TABLE IF NOT EXISTS resource_evidence(
                    id TEXT PRIMARY KEY,kind TEXT NOT NULL,resource_id TEXT NOT NULL,
                    revision TEXT NOT NULL,environment TEXT NOT NULL,method TEXT NOT NULL,
                    success INTEGER NOT NULL,result TEXT NOT NULL,created_ms INTEGER NOT NULL)
                """);
            exec(c,"CREATE INDEX IF NOT EXISTS resource_evidence_lookup ON resource_evidence(kind,resource_id,created_ms)");
            return null;
        });
    }
    public static void record(Connection c,String kind,String id,String revision,String method,boolean success,String result)throws SQLException{
        // 同毫秒结束的调用按写入顺序比较，避免随机 UUID 决定哪次结果显示为最近。
        var last=one(c,"SELECT MAX(created_ms) AS ms FROM resource_evidence WHERE kind=? AND resource_id=?",kind,id);
        long at=Math.max(now(),last.path("ms").asLong()+1);
        exec(c,"""
            INSERT INTO resource_evidence(id,kind,resource_id,revision,environment,method,success,result,created_ms)
            VALUES(?,?,?,?,?,?,?,?,?)
            """,UUID.randomUUID().toString(),kind,id,revision,ENVIRONMENT,method,success?1:0,result,at);
    }
    public static String apiSummary(JsonNode call,String error){
        String transport=call.hasNonNull("status")?"HTTP "+call.path("status").asInt():
                "notSent".equals(call.path("delivery").asText())?"请求未发出":"未取得有效响应";
        return error.isBlank()?transport:transport+" · "+error;
    }
    /** 与节点终态同事务提交。继承上一步的降级状态不会产生新的验证记录。 */
    public static void workflow(Connection c,JsonNode node,ApiError error)throws SQLException{
        JsonNode cfg=node.path("config");
        String type=node.path("type").asText();
        boolean success=error==null;
        String result=success?"已收到符合结构的结果":error.code;
        if("api".equals(type)&&cfg.hasNonNull("apiRevision")){
            if(!success){
                JsonNode call=error.data().path("apiCall");
                if(!call.isMissingNode())result=apiSummary(call,error.code);
            }
            record(c,"apis",cfg.path("apiId").asText(),cfg.path("apiRevision").asText(),"工作流接口调用",success,result);
        }
        if("function".equals(type))
            record(c,"functions",cfg.path("functionId").asText(),"v"+cfg.path("functionVersion").asText(),"工作流函数调用",success,result);
    }
    public static void recordMcp(Connection c,String id,long revision,String tool,String method,boolean success,String summary)throws SQLException{
        record(c,"mcp",id,Long.toString(revision),method,success,tool+" · "+summary);
        record(c,"mcp",id+"/"+tool,Long.toString(revision),method,success,summary);
    }
    public static String revision(JsonNode draft){
        return "draft-"+J.hash(draft);
    }
    public static ObjectNode latest(Connection c,String kind,String id,String revision)throws SQLException{
        return latest(c,kind,id,revision,"");
    }
    public static ObjectNode latest(Connection c,String kind,String id,String revision,String method)throws SQLException{
        var response=J.obj("environment",ENVIRONMENT,"revision",revision);
        var entry=one(c,"""
            SELECT revision,environment,method,success,result,created_ms FROM resource_evidence
            WHERE kind=? AND resource_id=? AND (?='' OR method=?)
            ORDER BY CASE WHEN revision=? AND environment=? THEN 0 ELSE 1 END,created_ms DESC,id DESC LIMIT 1
            """,kind,id,method,method,revision,ENVIRONMENT);
        if(entry==null)return response.put("state","unverified");
        boolean current=revision.equals(entry.path("revision").asText())&&ENVIRONMENT.equals(entry.path("environment").asText());
        boolean success=entry.path("success").asInt()==1;
        entry.put("at",stamp(entry.remove("created_ms").asLong())).put("success",success);
        response.set("latest",entry);
        if(current){
            if(success)response.set("lastSuccess",J.obj("method",entry.get("method"),"at",entry.get("at")));
            else{
                var prior=one(c,"""
                    SELECT method,created_ms FROM resource_evidence
                    WHERE kind=? AND resource_id=? AND revision=? AND environment=? AND success=1 AND (?='' OR method=?)
                    ORDER BY created_ms DESC,id DESC LIMIT 1
                    """,kind,id,revision,ENVIRONMENT,method,method);
                if(prior!=null)response.set("lastSuccess",prior.put("at",stamp(prior.remove("created_ms").asLong())));
            }
        }
        return response.put("state",current?(success?"verified":"failed"):"outdated");
    }
}

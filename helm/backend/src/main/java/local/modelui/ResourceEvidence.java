package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.UUID;
import org.springframework.stereotype.Component;
import static local.modelui.Db.*;

/** 证据只保留服务端生成的摘要。修订、发布版本或目标环境变化后，不沿用历史成功状态。 */
@Component
final class ResourceEvidence {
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
    static void record(Connection c,String kind,String id,String revision,String method,boolean success,String result)throws SQLException{
        // 同毫秒结束的调用按写入顺序比较，避免随机 UUID 决定哪次结果显示为最近。
        var last=one(c,"SELECT MAX(created_ms) AS ms FROM resource_evidence WHERE kind=? AND resource_id=?",kind,id);
        long at=Math.max(now(),last.path("ms").asLong()+1);
        exec(c,"""
            INSERT INTO resource_evidence(id,kind,resource_id,revision,environment,method,success,result,created_ms)
            VALUES(?,?,?,?,?,?,?,?,?)
            """,UUID.randomUUID().toString(),kind,id,revision,ENVIRONMENT,method,success?1:0,result,at);
    }
    static String apiSummary(JsonNode call,String error){
        String transport=call.hasNonNull("status")?"HTTP "+call.path("status").asInt():
                "notSent".equals(call.path("delivery").asText())?"请求未发出":"未取得有效响应";
        return error.isBlank()?transport:transport+" · "+error;
    }
    /** 与节点终态同事务提交。继承上一步的降级状态不会产生新的验证记录。 */
    static void workflow(Connection c,JsonNode node,ApiError error)throws SQLException{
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
    static void recordMcp(Connection c,String id,long revision,String tool,String method,boolean success,String summary)throws SQLException{
        record(c,"mcp",id,Long.toString(revision),method,success,tool+" · "+summary);
        record(c,"mcp",id+"/"+tool,Long.toString(revision),method,success,summary);
    }
    static String modelSummary(JsonNode node,Providers.Prepared request,ObjectNode receipt,ApiError failure){
        var cfg=node.path("config");
        var body=request.body();
        String submitted=body.path("reasoning_effort").asText(body.path("reasoning").path("effort").asText(
                "disabled".equals(body.path("thinking").path("type").asText())?"关闭":"未指定"));
        String result="节点配置 · "+cfg.path("modelId").asText("默认模型")+" / 推理 "+cfg.path("reasoningEffort").asText("默认")
            +" / Fast "+(cfg.path("fastMode").asBoolean()?"开启":"关闭")
            +"；实际提交 · "+request.model()+" / 推理 "+submitted+" / 服务层级 "+body.path("service_tier").asText("未指定")
            +"；供应方回执 · "+safeFlag(receipt.path("returnedModel").asText())+" / 推理强度未证实 / 服务层级 "+safeFlag(receipt.path("serviceTier").asText());
        return failure==null?result:result+" / "+failure.code;
    }
    private static String safeFlag(String value){return value.matches("[a-zA-Z0-9_.:-]{1,140}")?value:"未证实";}
    static String revision(JsonNode draft){
        return "draft-"+J.hash(draft);
    }
    static ObjectNode latest(Connection c,String kind,String id,String revision)throws SQLException{
        return latest(c,kind,id,revision,"");
    }
    static ObjectNode latest(Connection c,String kind,String id,String revision,String method)throws SQLException{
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

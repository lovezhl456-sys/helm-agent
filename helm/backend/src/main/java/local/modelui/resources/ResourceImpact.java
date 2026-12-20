package local.modelui.resources;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import java.util.Map;
import java.util.Set;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.core.ServerSettings;
import local.modelui.integration.function.FunctionsRuntime;
import local.modelui.integration.http.definition.HttpVersions;
import local.modelui.integration.model.McpSession;
import local.modelui.integration.model.Providers;
import local.modelui.integration.model.ProvidersConfig;
import local.modelui.integration.model.ProvidersHttp;
import local.modelui.knowledge.Knowledge;
import local.modelui.persistence.Db;
import local.modelui.resources.history.ResourceEvidence;
import local.modelui.web.protocol.ApiSupport;
import local.modelui.workflow.GraphOps;
import local.modelui.workflow.NodeFields;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import static local.modelui.core.Checks.decoded;
import static local.modelui.core.Checks.fields;
import static local.modelui.core.Checks.id;
import static local.modelui.core.Checks.limit;
import static local.modelui.core.Checks.positive;
import static local.modelui.core.Checks.uuid;
import static local.modelui.persistence.Db.one;

/** 统一的资源引用、验证记录与授权试调。响应不包含端点凭据、请求正文或历史会话。 */
@RestController
@RequestMapping(ServerSettings.PREFIX+"/resource-impact")
final class ResourceImpact {
    private final Db db;
    private final Providers providers;
    ResourceImpact(Db db,Providers providers){this.db=db;this.providers=providers;}
    @ExceptionHandler(ApiError.class) ResponseEntity<byte[]> error(ApiError e){return ApiSupport.json(e.status,J.obj("error",e.data()));}
    @GetMapping("/{kind}/{id}") ResponseEntity<byte[]> lookup(@PathVariable String kind,@PathVariable String id,@RequestParam Map<String,String> q){
        return ApiSupport.ok(read(kind,uuid(id),limit(q.get("page"),1,1000000)));
    }
    @GetMapping("/models/{provider}/{model}") ResponseEntity<byte[]> model(@PathVariable String provider,@PathVariable String model,@RequestParam Map<String,String> q){
        return ApiSupport.ok(read("models",provider+"/"+model,limit(q.get("page"),1,1000000)));
    }
    private ObjectNode read(String kind,String key,int page){
        TeamAccess.require("view",kind,key);
        var models=providers.health();
        String fallback=models.path("defaultModel").asText(null);
        return db.read(c->{
            var out=J.obj("id",key,"kind",kind,"available",true);
            String revision;
            switch(kind){
                case "knowledge" -> {
                    var lib=Knowledge.library(c,key);
                    revision=id(lib,"revision");out.set("name",lib.get("name"));
                    out.put("label","知识修订 "+revision);
                }
                case "functions" -> {
                    var f=one(c,"SELECT name,revision,latest,draft FROM functions WHERE id=?",key);
                    if(f==null)throw missing();
                    int latest=f.path("latest").asInt();
                    revision=ResourceEvidence.revision(decoded(f,"draft"));
                    out.set("name",f.get("name"));
                    out.put("label","草稿 r"+id(f,"revision")+(latest>0?" · 发布 v"+latest:" · 未发布"));
                    out.put("available",latest>0&&FunctionsRuntime.environment().path("available").asBoolean());
                    out.put("version",latest);
                    if(latest>0)out.set("published",ResourceEvidence.latest(c,kind,key,"v"+latest,"工作流函数调用"));
                }
                case "apis" -> {
                    var api=one(c,"SELECT revision,archived FROM http_asset_heads WHERE id=?",key);
                    if(api==null)throw missing();
                    revision=id(api,"revision");
                    var def=HttpVersions.version(c,key,api.path("revision").asLong()).def();
                    out.put("available",api.path("archived").asInt()==0);
                    out.set("name",def.get("name"));
                    out.put("label",def.path("method").asText()+" · 接口修订 "+revision);
                }
                case "mcp" -> {
                    var row=one(c,"SELECT name,revision,tools FROM mcp_servers WHERE id=?",key);
                    if(row==null)throw missing();
                    revision=id(row,"revision");
                    out.set("name",row.get("name"));
                    out.put("label","MCP 服务修订 "+revision);
                    var tools=out.putArray("tools");
                    for(var tool:decoded(row,"tools")){
                        String name=id(tool,"name"),ref=key+"/"+name;
                        tools.add(J.obj("name",name,"trialMode",permitted(key,revision,name),
                            "trial",ResourceEvidence.latest(c,kind,ref,revision,"受控试调"),
                            "workflow",ResourceEvidence.latest(c,kind,ref,revision,"工作流工具调用")));
                    }
                    out.put("available",!tools.isEmpty());
                }
                case "models" -> {
                    boolean found=false;
                    for(var m:models.path("models"))if(key.equals(id(m,"id")))found=true;
                    if(!found)throw missing();
                    out.put("name",key).put("label",key.equals(fallback)?"服务默认模型":"可选模型");
                    try{revision=ProvidersConfig.load(db.dir).generator(key).fingerprint();}
                    catch(ApiError absent){out.put("available",false);revision="not-configured";}
                }
                default -> throw missing();
            }
            out.set("evidence",ResourceEvidence.latest(c,kind,key,revision));
            out.set("references",new ResourceReferences(kind,key,fallback).read(c,page));
            return out;
        });
    }
    private static ApiError missing(){return new ApiError(404,"RESOURCE_NOT_FOUND","该资源不可用，请刷新后重试。");}
    // 授权绑定到服务、修订和具体工具。定义或地址改变后必须重新审核，不能由客户端自报只读。
    private static String permitted(String key,String revision,String tool){
        try{
            var rule=J.parse(System.getenv("MODEL_UI_MCP_TRIALS")).path(key);
            if(!revision.equals(rule.path("revision").asText()))return "";
            String type=rule.path("tools").path(tool).asText();
            return Set.of("readonly","isolated").contains(type)?type:"";
        }catch(RuntimeException invalid){return "";}
    }
    @PostMapping("/mcp/{id}/trial") ResponseEntity<byte[]> trial(@PathVariable String id,HttpServletRequest req)throws IOException{
        String key=uuid(id);
        TeamAccess.require("debug","mcp",key);
        var b=ApiSupport.body(req);
        fields(b,"revision","tool","arguments","consent");
        long rev=positive(b.path("revision"));
        String tool=b.path("tool").asText("");
        if(!b.path("consent").isBoolean()||!b.path("consent").asBoolean()||permitted(key,Long.toString(rev),tool).isBlank())
            throw new ApiError(403,"TRIAL_DENIED","仅允许执行当前修订中经授权、并已明确确认的只读或隔离工具。");
        var server=providers.mcp().get(key);
        if(server.revision()!=rev)throw new ApiError(409,"MCP_CHANGED","工具定义已更新，请重新核对。");
        JsonNode def=null;
        for(var item:server.tools())if(tool.equals(item.path("name").asText()))def=item;
        if(def==null)throw missing();
        var args=b.path("arguments");
        if(!args.isObject())throw ApiError.invalid("试调参数须为 JSON 对象。");
        GraphOps.recordLimit(args);
        NodeFields.validate(def.path("inputSchema"),args,"arguments");
        try(var session=McpSession.open(server,providers.http(),ProvidersHttp.ALWAYS)){
            var result=session.send("tools/call",J.obj("name",tool,"arguments",args),true);
            if(!result.path("content").isArray())throw new ApiError(422,"MCP_PROTOCOL","工具未返回 content 数组。");
            GraphOps.recordLimit(result);
            var success=!result.path("isError").asBoolean();
            var summary="参数 "+args.size()+" 项，返回 "+result.path("content").size()+" 个内容块，响应 "+GraphOps.bytes(J.json(result))+" 字节";
            db.tx(c->{ResourceEvidence.recordMcp(c,key,rev,tool,"受控试调",success,summary);return null;});
            // 任意 MCP 文本都可能回显凭据，试调入口只展示结构与可核对的内容指纹。
            var blocks=J.arr();
            for(var block:result.path("content")){
                String type=block.path("type").asText();
                blocks.add(J.obj("type",Set.of("text","image","audio","resource","resource_link").contains(type)?type:"other",
                    "bytes",GraphOps.bytes(J.json(block)),"digest",J.hash(block).substring(0,12)));
            }
            return ApiSupport.ok(J.obj("tool",tool,"revision",rev,"success",success,"summary",summary,"blocks",blocks));
        }catch(ApiError e){
            db.tx(c->{ResourceEvidence.recordMcp(c,key,rev,tool,"受控试调",false,e.code);return null;});
            throw e;
        }
    }
}

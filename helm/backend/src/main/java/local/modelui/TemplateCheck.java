package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.*;
import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import java.sql.*;
import java.util.*;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
import static local.modelui.Checks.*;
import static local.modelui.Db.*;

/** 模板、画布共用的依赖预检。这里只读配置和定义，不向模型、业务接口或工具发送请求。 */
@RestController
@RequestMapping(Application.PREFIX+"/template-check")
final class TemplateCheck {
    private final Runs runs;
    private static final Set<String> PURE=Set.of("start","end","prompt","classify","branch","variable","merge","text","tool");
    TemplateCheck(Runs runs){this.runs=runs;}
    @ExceptionHandler(ApiError.class) ResponseEntity<byte[]> error(ApiError e){return Api.json(e.status,J.obj("error",e.data()));}
    @PostMapping("/run") ResponseEntity<byte[]> run(HttpServletRequest r)throws IOException{
        var body=Api.body(r);
        TeamAccess.validateBody("/runs",body);
        return Api.reply(runs.submit(uuid(r.getHeader("Idempotency-Key")),body,null,
            new Approval(r.getHeader("X-Preflight"),"yes".equals(r.getHeader("X-External-Consent")))));
    }
    @PostMapping({"","/partial"}) ResponseEntity<byte[]> check(HttpServletRequest r)throws IOException{
        boolean partial=r.getRequestURI().endsWith("/partial");
        var b=Api.body(r);
        var keys=new ArrayList<>(List.of("graph"));
        if(partial)keys.addAll(List.of("input","selected"));
        if(b.has("workflowId"))keys.addAll(List.of("workflowId","workflowRevision"));
        fields(b,keys.toArray(String[]::new));
        String wf=b.has("workflowId")?uuid(id(b,"workflowId")):null;
        TeamAccess.require(partial?"debug":"view","workflows",wf);
        return Api.ok(runs.db.read(c->{
            var graph=GraphOps.parse(b.path("graph"));
            if(wf!=null){
                var current=Workflows.current(c,wf);
                if(current.path("revision").asLong()!=positive(b.path("workflowRevision"))
                    ||!J.hash(graph).equals(J.hash(decoded(current,"graph_json"))))throw Workflows.stale();
            }
            AgentTemplate.checkWorkflowResources(c,wf,graph);
            for(var node:graph.path("nodes"))if("flowSlot".equals(node.path("type").asText())){
                TeamAccess.graph(graph);
                AgentTemplate.expandExplicit(c,graph,wf==null?Set.of():Set.of(wf));
                graph=GraphOps.parse(graph);
                break;
            }
            AgentTemplate.prepareRun(c,wf,graph,false);
            var report=inspect(c,runs.providers,graph,runs.providers.profile(graph),false);
            if(!partial)return report;
            return partial(graph,b,report);
        }));
    }
    record Approval(String token,boolean consent){
        void requireReady(Connection c,Providers providers,ObjectNode graph,JsonNode profile)throws SQLException{
            var report=requireDependencies(c,providers,graph,profile);
            if(!report.path("token").asText().equals(token))
                throw new ApiError(409,"PREFLIGHT_CHANGED","画布或依赖已变更，请重新检查。");
            if(report.path("external").asBoolean()&&!consent)
                throw new ApiError(409,"EXTERNAL_CONFIRMATION","请先确认本次外部调用范围及写入风险。");
        }
    }
    static ObjectNode requireDependencies(Connection c,Providers providers,ObjectNode graph,JsonNode profile)throws SQLException{
        return requireDependencies(c,providers,graph,profile,false);
    }
    static ObjectNode requireDependencies(Connection c,Providers providers,ObjectNode graph,JsonNode profile,boolean frozen)throws SQLException{
        TeamAccess.graph(graph);
        var report=inspect(c,providers,graph,profile,frozen);
        for(var item:report.path("nodes"))if(item.has("blocked")){
            // 服务端解析的默认模型也受成员范围约束，权限拒绝不能被当成普通的资源失效。
            if("TEAM_DENIED".equals(item.path("code").asText()))throw TeamAccess.denied();
            if("MCP_SCHEMA_UNSUPPORTED".equals(item.path("code").asText()))
                throw new ApiError(422,"MCP_SCHEMA_UNSUPPORTED",item.path("blocked").asText()).node(item.path("id").asText());
            throw new ApiError(422,"DEPENDENCY_MISSING",item.path("blocked").asText()).node(item.path("id").asText());
        }
        return report;
    }
    private static ObjectNode inspect(Connection c,Providers p,ObjectNode graph,JsonNode profile,boolean frozen)throws SQLException{
        var nodes=J.arr();
        var reasons=new HashMap<String,String>();
        boolean ready=true,external=false,write=false;
        for(var n:GraphOps.order(graph)){
            String id=n.path("id").asText(),type=n.path("type").asText();
            JsonNode cfg=n.path("config");
            var item=nodes.addObject().put("id",id).put("name",n.path("name").asText()).put("type",type);
            try{
                TeamAccess.graph(J.obj("nodes",J.arr(n)));
                switch(type){
                    case "llm" -> {
                        external=true;
                        var model=profile.path("nodes").path(id);
                        McpToolPolicy.describe(model,item);
                        if(cfg.has("requiredTool")){
                            String required=cfg.path("requiredTool").asText();
                            boolean bound=false;
                            for(var ref:cfg.path("mcpTools"))if(ref.asText().endsWith("/"+required))bound=true;
                            if(!bound)throw new ApiError(422,"MCP_TOOL_MISSING","请先绑定 "+required+"。");
                        }
                        TeamAccess.require("view","models",model.path("id").asText());
                        item.put("model",model.path("id").asText());
                        if(cfg.path("mcpTools").isArray()&&!cfg.path("mcpTools").isEmpty()){
                            p.selectedTools(n,profile);
                            item.put("tools",cfg.path("mcpTools").size());
                            // 发现工具不代表工具无副作用，未知工具按可能写入处理。
                            write=true;
                        }
                        var config=ProvidersConfig.load(p.db.dir);
                        ProvidersModel.checkOptions(cfg,config.resolve(n,profile));
                        if(model.has("backup")){
                            String backup=model.path("backup").path("id").asText();
                            TeamAccess.require("view","models",backup);
                            item.put("backupModel",backup);
                            config.resolveBackup(n,profile);
                        }
                    }
                    case "knowledge" -> {
                        if(cfg.hasNonNull("libraryId"))Knowledge.library(c,cfg.path("libraryId").asText());
                        else item.put("source","内置示例知识");
                    }
                    case "recall" -> { for(var ref:cfg.path("libraries"))Knowledge.library(c,ref.asText()); }
                    case "function" -> {
                        if(one(c,"SELECT 1 FROM function_versions WHERE function_id=? AND version=?",
                            cfg.path("functionId").asText(),cfg.path("functionVersion").asInt())==null)
                            throw ApiError.invalid("找不到选定的函数发布版本，请重新选择。");
                        if(!FunctionsRuntime.environment().path("available").asBoolean())
                            throw ApiError.invalid("Python 运行环境不可用，请先修复环境。");
                    }
                    case "api" -> {
                        external=true;
                        long version;
                        if(frozen){
                            // 恢复只允许使用旧图固定的接口修订，不能把当前最新接口悄悄带回旧图。
                            if(one(c,"SELECT 1 FROM http_asset_heads WHERE id=? AND archived=0",cfg.path("apiId").asText())==null)
                                throw HttpAssets.missing();
                            version=cfg.path("apiRevision").asLong();
                        }else{
                            var copy=n.deepCopy();
                            HttpAssets.freeze(c,J.obj("nodes",J.arr(copy)));
                            version=copy.path("config").path("apiRevision").asLong();
                        }
                        var def=HttpAssets.version(c,cfg.path("apiId").asText(),version).def();
                        String method=def.path("method").asText();
                        item.put("method",method).put("revision",version);
                        write|=!Set.of("GET","HEAD").contains(method);
                    }
                    case "tool" -> item.put("source","内置示例数据，未连接客户系统");
                    default -> {}
                }
            }catch(ApiError e){
                ready=false;item.put("blocked",e.getMessage()).put("code",e.code);
            }
            // 部分验证仅接受无副作用的内置计算，保守跳过所有依赖受阻节点的下游。
            String reason=item.path("blocked").asText("");
            if(reason.isEmpty()&&!PURE.contains(type)&&!(type.equals("knowledge")&&!cfg.hasNonNull("libraryId")))
                reason="需要真实资源、人工确认或独立运行环境";
            for(var e:graph.path("edges")){
                if(!reason.isEmpty())break;
                if(id.equals(e.path("from").asText())&&e.has("route"))reason="需在完整流程中判断路由";
                if(id.equals(e.path("to").asText())&&reasons.containsKey(e.path("from").asText()))
                    reason="依赖跳过的上游 "+e.path("from").asText();
            }
            if(!reason.isEmpty()){reasons.put(id,reason);item.put("skip",reason);}
        }
        return J.obj("ready",ready,"external",external,"write",write,"nodes",nodes,
            "token",J.hash(J.arr(TeamAccess.scope(),graph,profile,nodes)));
    }
    private static ObjectNode partial(ObjectNode graph,JsonNode body,ObjectNode report){
        String input=body.path("input").asText("");
        if(input.isBlank()||GraphOps.bytes(input)>16384)throw ApiError.invalid("请输入不超过 16 KiB 的样例。");
        var selected=new LinkedHashSet<String>();
        if(body.path("selected").isArray())for(var item:body.path("selected"))selected.add(item.asText());
        if(selected.isEmpty())throw ApiError.invalid("请明确选择需要部分验证的内置节点。");
        var allowed=new HashSet<String>();
        for(var item:report.path("nodes"))if(!item.has("skip"))allowed.add(item.path("id").asText());
        if(!allowed.containsAll(selected))throw ApiError.invalid("部分验证仅允许当前可独立执行的内置节点，请重新检查。");
        var values=new HashMap<String,JsonNode>();
        var taken=new HashSet<String>();
        var steps=J.arr();
        int ordinal=-1;
        for(var n:GraphOps.order(graph)){
            ++ordinal;
            String id=n.path("id").asText();
            var step=steps.addObject().put("id",id).put("name",n.path("name").asText());
            var item=report.path("nodes").get(ordinal);
            if(!selected.contains(id)){step.put("skip",item.path("skip").asText("未选择此节点"));continue;}
            var prior=new ArrayList<JsonNode>();
            boolean missing=false;
            for(var e:graph.path("edges"))if(id.equals(e.path("to").asText())){
                String parent=e.path("from").asText();
                if(!selected.contains(parent))missing=true;
                if(taken.contains(e.path("id").asText()))prior.add(values.get(parent));
            }
            if(missing||prior.isEmpty()&&!n.path("type").asText().equals("start")){
                step.put("skip",missing?"上游未选择":"本次未走此分支");continue;
            }
            var context=GraphOps.inputs(prior,input).context();
            NodeFields.attachSources((ObjectNode)n,graph,values,taken,context);
            var result=GraphOps.deterministic(n,context,prior,ordinal);
            var out=result.output();out.remove("nodes");
            GraphOps.outputLimit(out);values.put(id,out);
            step.put("text",out.path("text").asText());
            for(var edge:EngineTransitions.nextEdges(graph,(ObjectNode)n,result.port()))taken.add(edge.path("id").asText());
        }
        return J.obj("status","partial","steps",steps,"executed",values.size());
    }
}

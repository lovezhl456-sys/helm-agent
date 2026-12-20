package local.modelui.quality.release;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import local.modelui.access.TeamAccess;
import local.modelui.agent.AgentTemplate;
import local.modelui.agent.Agents;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.execution.Preflight;
import local.modelui.integration.http.HttpAssets;
import local.modelui.integration.model.ProvidersConfig;
import local.modelui.persistence.Db;
import local.modelui.quality.data.QualityPromotion;
import local.modelui.quality.references.KnowledgeReferences;
import local.modelui.quality.runtime.QualityRuntime;
import local.modelui.workflow.GraphOps;
import local.modelui.workflow.Workflows;

import static local.modelui.quality.data.QualityStore.get;
import static local.modelui.quality.data.QualityStore.id;
import static local.modelui.quality.data.QualityStore.list;
import static local.modelui.quality.data.QualityStore.page;
import static local.modelui.quality.data.QualityStore.require;
import static local.modelui.quality.data.QualityStore.save;

/** 只冻结受理时真正采用的图、依赖与配置。知识库持有引用，凭据由服务端解析。 */
public final class QualityReleases {
    final QualityRuntime q;
    public QualityReleases(QualityRuntime q){this.q=q;}

    ObjectNode preview(Connection c,String agent)throws SQLException{
        var a=Agents.row(c,agent);
        var wf=Workflows.current(c,a.path("workflow_id").asText());
        ObjectNode graph=GraphOps.parse(Checks.decoded(wf,"graph_json"));
        AgentTemplate.checkResources(c,agent,graph);
        try{
            AgentTemplate.expandExplicit(c,graph,Set.of(wf.path("id").asText()));
            AgentTemplate.prepareRun(c,wf.path("id").asText(),graph,true);
        }catch(ApiError e){throw e;}catch(Exception e){throw ApiError.invalid("无法展开已保存的业务流程。");}
        HttpAssets.freeze(c,graph);
        // 不登记无法恢复模型身份的发布物。普通试运行仍沿用原来的错误提示。
        var config=ProvidersConfig.load(q.db().dir);
        var profile=config.profile(graph);
        TeamAccess.requireModels("view",profile);
        ObjectNode pins=J.obj(),revs=J.obj();
        for(var node:graph.path("nodes"))for(var value:node.path("config").path("mcpTools")){
            String server=value.asText().split("/",2)[0];
            if(pins.has(server))continue;
            try {
                var actual=q.providers().mcp().get(server);
                pins.set(server,actual.publicInfo());
                revs.put(server,actual.revision());
            } catch(ApiError e){throw e.node(node.path("id").asText());}
        }
        profile.set("mcpPinned",pins);
        profile.set("mcpRevisions",revs);
        // 生成时有效的草稿可能已经悬空。预览和写事务都按本次准备冻结的展开图校验。
        Preflight.requireDependencies(c,q.providers(),graph,profile);
        ObjectNode draft=J.obj("agentId",agent,"workflowId",wf.get("id"),"workflowRevision",wf.get("revision"),
            "templateRevision",a.get("template_revision"),"agentRevision",a.get("revision"),"graph",graph,
            "config",Checks.decoded(a,"config"),"profile",profile);
        index(draft);
        draft.put("dependencyDigest",J.hash(J.arr(draft.get("manifestDigest"),KnowledgeReferences.librariesDigest(c,graph))));
        return draft;
    }
    private static void index(ObjectNode r){
        var sources=J.obj();var deps=J.arr();var seen=new HashSet<String>();
        for(JsonNode n:r.path("graph").path("nodes")){
            var cfg=n.path("config");
            String node=n.path("id").asText();
            // 策略节点在依赖清单公开实际主备模型编号，连接配置仍只由 profileDigest 固定。
            var model=r.path("profile").path("nodes").path(node);
            if(model.has("toolCallMode")||model.has("toolPolicy")){
                add(deps,seen,"model",model.path("id").asText(),0);
                if(model.has("backup"))add(deps,seen,"model",model.path("backup").path("id").asText(),0);
            }
            var src=cfg.hasNonNull("origin")?cfg.path("origin"):J.obj("workflowId",r.get("workflowId"),"revision",r.get("workflowRevision"),"nodeId",node);
            sources.set(node,src);
            if(cfg.has("origin"))add(deps,seen,"workflow",src.path("workflowId").asText(),src.path("revision").asLong());
            if(cfg.hasNonNull("apiId"))add(deps,seen,"api",cfg.path("apiId").asText(),cfg.path("apiRevision").asLong());
            if(cfg.hasNonNull("functionId"))add(deps,seen,"python",cfg.path("functionId").asText(),cfg.path("functionVersion").asLong());
            if(cfg.hasNonNull("libraryId"))add(deps,seen,"knowledge",cfg.path("libraryId").asText(),0);
            for(var lib:cfg.path("libraries"))add(deps,seen,"knowledge",lib.asText(),0);
            for(var ref:cfg.path("mcpTools")){
                String server=ref.asText().split("/",2)[0];
                add(deps,seen,"mcp",server,r.path("profile").path("mcpRevisions").path(server).asLong());
            }
        }
        var manifest=J.obj("dependencies",deps,"sources",sources,"workflowId",r.get("workflowId"),
            "workflowRevision",r.get("workflowRevision"),"agentRevision",r.get("agentRevision"),
            "templateRevision",r.get("templateRevision"),"graphDigest",J.hash(r.path("graph")),
            "profileDigest",J.hash(r.path("profile")),"configDigest",J.hash(r.path("config")));
        r.set("manifest",manifest);
        r.set("dependencies",deps);
        r.put("manifestDigest",J.hash(manifest)).put("dependencyDigest",J.hash(manifest));
    }
    private static void add(ArrayNode out,Set<String> seen,String kind,String resource,long revision){
        if(resource.isEmpty()||!seen.add(kind+"/"+resource+"/"+revision))return;
        var d=J.obj("objectKind",kind,"resourceId",resource);
        if(revision>0)d.put("revision",revision);
        out.add(d);
    }
    static ArrayNode upgrades(Connection c,JsonNode r)throws SQLException{
        var out=J.arr();
        for(var d:r.path("dependencies")){
            String sql=switch(d.path("objectKind").asText()){
                case "workflow" -> "SELECT revision AS rev FROM workflows WHERE id=? AND deleted_ms IS NULL";
                case "mcp" -> "SELECT revision AS rev FROM mcp_servers WHERE id=?";
                case "api" -> "SELECT revision AS rev FROM http_asset_heads WHERE id=? AND archived=0";
                case "python" -> "SELECT latest AS rev FROM functions WHERE id=?";
                default -> null;
            };
            if(sql==null)continue;
            var latest=Db.one(c,sql,d.path("resourceId").asText());
            if(latest==null||latest.path("rev").asLong()>d.path("revision").asLong()){
                ObjectNode entry=d.deepCopy();entry.set("availableRevision",latest==null?null:latest.get("rev"));out.add(entry);
            }
        }
        return out;
    }
    ObjectNode checkedDraft(Connection c,String agent,ObjectNode b)throws SQLException{
        if(!b.path("reason").isTextual()||b.path("reason").asText().isBlank()||b.path("reason").asText().length()>2000)
            throw ApiError.invalid("请填写操作原因，最多 2000 字。").at("reason");
        var r=preview(c,agent);
        for(String k:List.of("agentRevision","workflowRevision","dependencyDigest"))
            if(!r.path(k).asText().equals(b.path(k).asText()))throw new ApiError(409,"SOURCE_CHANGED","配置已改变，请重新核对稳定版本。").at(k);
        return r;
    }
    public ObjectNode register(Connection c,ObjectNode b)throws SQLException{
        String agent=Checks.uuid(b.path("agentId").asText());
        if(get(c,"bindings",agent)!=null)throw new ApiError(409,"BASELINE_EXISTS","此 Agent 已登记稳定版本，请通过实验审批变更。");
        var r=checkedDraft(c,agent,b);
        var id=id();
        r.put("id",id).put("releaseId",id).put("status","verified").put("reason",b.path("reason").asText()).put("actor",TeamAccess.actor());
        save(c,"releases",r);
        // 首次登记没有上一代实验，明确标记可跳过旧数据的升稳链核验。
        save(c,"bindings",J.obj("id",agent,"agentId",agent,"stableReleaseId",id,"status","active",
                QualityPromotion.STABLE,null));
        return J.obj("releaseId",id,"manifestDigest",r.get("manifestDigest"),"revision",1,"agentId",agent);
    }
    public static ObjectNode candidate(Connection c,ObjectNode base,ObjectNode graph,ObjectNode overrides)throws SQLException{
        ObjectNode r=base.deepCopy();
        // 升稳后的候选仍是下一次构建的基线。来源只属于本次创建，不从上个发布物继承。
        r.remove(List.of("sourceKind","candidateId","repairId","restoreFromReleaseId","requestedBy","requestedAt","proposalDigest","reason","actor"));
        r.setAll(overrides.deepCopy());
        String id=id();
        r.set("graph",graph.deepCopy());
        r.put("id",id).put("releaseId",id).put("parentId",base.path("id").asText()).put("baseReleaseId",base.path("id").asText())
            .put("status","candidate").put("agentId",base.path("agentId").asText());
        GraphOps.order(graph);
        index(r);
        r.put("dependencyDigest",J.hash(J.arr(r.get("manifestDigest"),KnowledgeReferences.librariesDigest(c,graph))));
        return save(c,"releases",r);
    }
    public ObjectNode summaries(Connection c,ObjectNode b)throws SQLException{
        String a=Checks.uuid(b.path("agentId").asText());
        var binding=get(c,"bindings",a);
        var result=J.obj("agentId",a,"stableReleaseId",binding==null?null:binding.get("stableReleaseId"));
        try{
            var draft=preview(c,a);
            for(var k:List.of("agentRevision","workflowId","workflowRevision","dependencyDigest"))result.set(k,draft.get(k));
            if(binding!=null&&!b.hasNonNull("releaseId")){
                var stable=require(c,"releases",binding.path("stableReleaseId").asText());
                result.set("draftChanges",QualityDrafts.comparison(stable,draft));
            }
        }catch(ApiError e){
            // 主图来源或归属校验失败沿用原有的拒绝契约。依赖失效只禁用草稿，稳定版仍可查看。
            if(e.status==403||e.status>=500||"AGENT_NOT_FOUND".equals(e.code)||"AGENT_TEMPLATE_INVALID".equals(e.code))throw e;
            result.set("draftError",e.data());
        }
        var items=J.arr();
        for(var entry:list(c,"releases",a,null)){
            var item=(ObjectNode)entry;
            if(b.hasNonNull("releaseId")&&!b.path("releaseId").equals(item.get("releaseId")))continue;
            item.put("stable",result.path("stableReleaseId").equals(item.get("releaseId")));
            item.remove("profile");
            if(!b.hasNonNull("releaseId"))item.remove(List.of("graph","config"));
            var upgrades=upgrades(c,item);
            item.set("availableUpgrades",upgrades);
            if(item.path("stable").asBoolean())result.set("availableUpgrades",upgrades);
            items.insert(0,item);
        }
        if(b.hasNonNull("releaseId")&&items.isEmpty())throw new ApiError(404,"RELEASE_NOT_FOUND","找不到该版本。");
        result.setAll(page(items,b));
        return result;
    }
}

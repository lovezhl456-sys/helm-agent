package local.modelui.quality.repair;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import local.modelui.access.TeamAccess;
import local.modelui.agent.Agents;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.integration.model.McpToolPolicy;
import local.modelui.integration.model.ProvidersConfig;
import local.modelui.integration.model.ProvidersModel;
import local.modelui.persistence.Db;
import local.modelui.quality.data.QualityStore;
import local.modelui.quality.data.RecoveryData;
import local.modelui.quality.references.KnowledgeReferences;
import local.modelui.quality.release.QualityKnowledgeImpact;
import local.modelui.quality.release.QualityReleases;
import local.modelui.quality.runtime.QualityRuntime;
import local.modelui.workflow.Workflows;

import static local.modelui.quality.data.RecoveryData.digest;
import static local.modelui.quality.data.RecoveryData.entity;
import static local.modelui.quality.data.RecoveryData.missing;
import static local.modelui.quality.data.RecoveryData.required;
import static local.modelui.quality.data.RecoveryData.resource;
import static local.modelui.quality.data.RecoveryData.stale;

public final class QualityCandidates {
    private QualityCandidates(){}
    public static ObjectNode view(Connection c,ObjectNode b)throws SQLException{
        var out=resource(c,"changes",b,"candidateId");
        var release=QualityStore.require(c,"releases",out.path("releaseId").asText());
        out.set("availableUpgrades",QualityChangeSet.upgrades(c,release));
        out.set("dependencies",release.path("manifest"));
        out.remove("worker");
        return out;
    }
    private static boolean servingKnowledge(Connection c,String agent,String release,JsonNode changes)throws SQLException{
        if(!changes.isArray()||changes.size()!=1)return false;
        var edit=changes.get(0);
        if(!"knowledge".equals(edit.path("objectKind").asText())||!"content".equals(edit.path("fieldPath").asText()))return false;
        for(var ref:KnowledgeReferences.references(c,required(edit,"resourceId")))
            if(agent.equals(ref.path("agentId").asText())&&release.equals(ref.path("releaseId").asText()))return true;
        return false;
    }
    private static ObjectNode base(Connection c,JsonNode task,JsonNode changes)throws SQLException{
        String a=required(task,"agentId"), id=required(task,"baseReleaseId");
        var ref=QualityStore.require(c,"bindings",a);
        if(!id.equals(ref.path("stableReleaseId").asText())&&!servingKnowledge(c,a,id,changes))throw stale();
        var base=QualityStore.require(c,"releases",id);
        if(!a.equals(base.path("agentId").asText()))throw missing();
        return base;
    }

    // 后台修复不会继承登录身份。新子图可能首次引入备用模型、默认模型或其他资源。
    private static void checkMember(Connection c,String actor,JsonNode task,QualityChangeSet draft)throws SQLException{
        if(actor.isEmpty()||actor.equals("local")||actor.equals("inspection"))return;
        var row=Db.one(c,"SELECT id,name,actions,resources,revision FROM team_members WHERE id=? AND active=1",actor);
        if(row==null)throw TeamAccess.denied();
        var member=TeamAccess.principal(c,row,"");
        if(!member.can("edit","agents",task.path("agentId").asText())
                ||!TeamAccess.canReadGraph(member,draft.graph)||!TeamAccess.canReadModels(member,draft.profile))
            throw TeamAccess.denied();
    }

    // 已有工具继续使用固定定义。仅对新接入的服务读取注册信息，并核对所有工具确实存在。
    private static String pinDependencies(QualityRuntime q,Connection c,QualityChangeSet draft,JsonNode base,JsonNode task)throws SQLException {
        var bindings=J.obj();
        var changed=new ArrayList<JsonNode>();
        JsonNode registered=draft.profile.path("nodes");
        ProvidersConfig config=null;
        JsonNode availableModels=null;
        for(var n:draft.graph.path("nodes")){
            if(!"llm".equals(n.path("type").asText()))continue;
            String id=required(n,"id");
            var old=RecoveryData.node(base.path("graph"),id);
            var cfg=n.path("config");
            var prior=old==null?J.obj():old.path("config");
            boolean sameModel=old!=null&&"llm".equals(old.path("type").asText())&&registered.has(id)
                    &&prior.path("modelId").equals(cfg.path("modelId"));
            if(sameModel&&prior.path("toolCallMode").equals(cfg.path("toolCallMode"))
                    &&prior.path("backupModelId").equals(cfg.path("backupModelId"))
                    &&prior.path("backupTriggers").equals(cfg.path("backupTriggers"))
                    &&prior.path("allowFencedExamples").equals(cfg.path("allowFencedExamples"))
                    &&prior.path("toolPolicy").equals(cfg.path("toolPolicy"))){
                bindings.set(id,registered.get(id));
            }else{
                // 只刷新本次升级明确换掉的绑定。策略变化不能顺带漂移到当前默认模型。
                if(config==null){
                    config=ProvidersConfig.load(q.db().dir);
                    availableModels=config.profile(draft.graph);
                }
                var binding=(ObjectNode)availableModels.path("nodes").get(id);
                var fixed=registered.path(id);
                if(sameModel){
                    binding.set("id",fixed.get("id"));
                    binding.set("fingerprint",fixed.get("fingerprint"));
                }
                if(binding.has("backup")&&binding.path("backup").path("id").equals(fixed.path("backup").path("id")))
                    binding.set("backup",fixed.get("backup"));
                changed.add(n);
                bindings.set(id,binding);
            }
        }
        draft.profile.set("nodes",bindings);
        // 先核对访问范围，再报告模型可用性，避免泄露未授权模型的配置状态。
        checkMember(c,task.path("requestedBy").asText(),task,draft);
        checkMember(c,task.path("approval").path("actor").asText(),task,draft);
        for(var n:changed){
            ProvidersModel.checkOptions(n.path("config"),config.resolve(n,draft.profile));
            if(bindings.path(n.path("id").asText()).has("backup"))config.resolveBackup(n,draft.profile);
        }
        JsonNode previous=draft.profile.path("mcpPinned");
        ObjectNode pins=J.obj(),versions=J.obj();
        for(var node:draft.graph.path("nodes"))for(var value:node.path("config").path("mcpTools")){
            String[] parts=value.asText().split("/",2);
            if(parts.length!=2)throw RecoveryData.invalidChange();
            String server=parts[0];
            if(!pins.has(server)){
                JsonNode definition=previous.has(server)?previous.get(server):q.providers().mcp().get(server).publicInfo();
                pins.set(server,definition);
                versions.set(server,definition.get("revision"));
            }
            var tool=RecoveryData.toolDefinition(pins.path(server),parts[1]);
            if(tool==null)throw new ApiError(422,"MCP_TOOL_MISSING","候选引用的 MCP 工具已不可用，请核对工具修订。")
                .node(node.path("id").asText());
            if(bindings.path(node.path("id").asText()).has("toolPolicy"))
                McpToolPolicy.checkSchema(tool.path("inputSchema"));
        }
        draft.profile.set("mcpPinned",pins);draft.profile.set("mcpRevisions",versions);
        for (var n:draft.graph.path("nodes")) {
            if (n.at("/config/toolPolicy/operation").has("status")) q.providers().selectedTools(n,draft.profile);
        }
        return digest(J.arr(draft.graph,draft.profile,draft.config));
    }

    static void prepare(QualityRuntime q,Connection c,ObjectNode row,JsonNode changes)throws Exception{
        var base=base(c,row,changes);
        var draft=new QualityChangeSet(c,base);
        var list=draft.apply(changes);
        var proposal=J.obj("baseReleaseId",row.get("baseReleaseId"),"changes",list,"sourceDigest",source(c,base,list));
        proposal.put("candidateDigest",pinDependencies(q,c,draft,base,row));
        row.set("proposal",proposal);
        var refs=row.putArray("sourceRefs");
        for(var d:list){
            var src=J.obj("workflowId",base.get("workflowId"),"nodeId",d.get("nodeId"),"edgeId",d.get("edgeId"),
                "fieldPath",d.get("fieldPath"),"sourceRevision",d.get("sourceRevision"),"resourceId",d.get("resourceId"));
            if(d.hasNonNull("origin"))src.set("origin",d.get("origin"));
            refs.add(src);
            ((ObjectNode)d).set("evidenceRefs",row.get("evidenceRefs"));
        }
        row.put("proposalDigest",digest(proposal));
    }
    private static String source(Connection c,JsonNode base,JsonNode changes)throws SQLException{
        var current=Agents.row(c,base.path("agentId").asText());
        var wf=Workflows.current(c,current.path("workflow_id").asText());
        var heads=J.arr(current.get("revision"),wf.get("revision"),base.get("releaseId"));
        for(JsonNode change:changes){
            String id=change.path("resourceId").asText();
            String sql=switch(change.path("objectKind").asText()){
                case "api" -> "SELECT revision,archived FROM http_asset_heads WHERE id=?";
                case "python" -> "SELECT latest,revision FROM functions WHERE id=?";
                case "mcp" -> "SELECT revision FROM mcp_servers WHERE id=?";
                case "knowledge" -> "SELECT revision FROM kb_libraries WHERE id=?";
                case "workflow" -> "SELECT revision,deleted_ms FROM workflows WHERE id=?";
                default -> "";
            };
            if(!sql.isEmpty()&&!id.isBlank())heads.add(Db.one(c,sql,id));
            if(change.hasNonNull("origin"))heads.add(Db.one(c,"SELECT revision,deleted_ms FROM workflows WHERE id=?",change.path("origin").path("workflowId").asText()));
        }
        return digest(heads);
    }
    static void verify(Connection c,JsonNode row)throws SQLException{
        JsonNode p=row.path("proposal");var base=base(c,row,p.path("changes"));
        if(!row.path("proposalDigest").asText().equals(digest(p))
            ||!p.path("sourceDigest").asText().equals(source(c,base,p.path("changes"))))throw stale();
    }
    static ObjectNode build(QualityRuntime q,Connection c,ObjectNode row)throws Exception{
        verify(c,row);
        var existing=QualityStore.list(c,"changes",row.path("agentId").asText(),row.path("id").asText());
        if(!existing.isEmpty())return (ObjectNode)existing.get(0);
        var base=base(c,row,row.path("proposal").path("changes"));
        var draft=new QualityChangeSet(c,base);
        var list=draft.apply(row.path("proposal").path("changes"));
        String actual=pinDependencies(q,c,draft,base,row);
        if(!actual.equals(row.path("proposal").path("candidateDigest").asText(actual)))throw stale();
        var candidate=entity(row.path("agentId").asText(),"candidateId",row.path("id").asText(),"built");
        candidate.put("sourceKind","repair");
        candidate.set("baseReleaseId",base.get("releaseId"));
        if(row.hasNonNull("requestedBy"))candidate.set("requestedBy",row.get("requestedBy"));
        candidate.set("requestedAt",row.get("createdAt"));
        candidate.set("repairId",row.get("id"));candidate.set("changes",row.path("proposal").path("changes"));
        candidate.set("proposalDigest",row.get("proposalDigest"));
        candidate.putArray("batchIds");
        var overrides=J.obj("profile",draft.profile,"config",draft.config,"candidateId",candidate.get("candidateId"),
                "sourceKind",candidate.get("sourceKind"),"repairId",candidate.get("repairId"));
        var release=QualityReleases.candidate(c,base,draft.graph,overrides);
        candidate.set("releaseId",release.get("releaseId"));
        candidate.put("manifestDigest",release.path("manifestDigest").asText(digest(release.path("manifest"))));
        candidate.set("validation",J.obj("valid",true,"nodeCount",draft.graph.path("nodes").size()));
        for(JsonNode change:list)if(change.hasNonNull("chunkId")){
            var record=QualityKnowledgeImpact.create(c,candidate,change);
            candidate.set("knowledgeChangeId",record.get("knowledgeChangeId"));
            candidate.set("impactId",record.get("impactId"));
        }
        return QualityStore.save(c,"changes",candidate);
    }
}

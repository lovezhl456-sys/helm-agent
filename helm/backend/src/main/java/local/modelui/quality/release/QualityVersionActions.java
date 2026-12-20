package local.modelui.quality.release;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.List;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.execution.Preflight;
import local.modelui.quality.data.QualityPromotion;
import local.modelui.quality.data.QualityStore;
import local.modelui.quality.references.KnowledgeReferences;
import local.modelui.quality.runtime.QualityRuntime;

import static local.modelui.quality.data.QualityData.text;
import static local.modelui.quality.data.QualityStore.get;
import static local.modelui.quality.data.RecoveryData.missing;
import static local.modelui.quality.data.RecoveryData.required;
import static local.modelui.quality.data.RecoveryData.stale;

/** 版本比较与恢复只读发布快照。恢复请求创建新候选，不改 Agent 草稿、稳定绑定或共享资源。 */
public final class QualityVersionActions {
    private QualityVersionActions(){}

    private static ObjectNode release(Connection c,String agent,String key)throws SQLException{
        var value=get(c,"releases",key);
        if(value==null||!agent.equals(text(value,"agentId")))throw missing();
        TeamAccess.require("view","workflows",text(value,"workflowId"));
        TeamAccess.graph(value.path("graph"));
        TeamAccess.requireModels("view",value.path("profile"));
        return value;
    }

    public static ObjectNode preview(Connection c,QualityRuntime q,ObjectNode body)throws SQLException{
        TeamAccess.checkRevision(c,TeamAccess.current());
        String a=Checks.uuid(required(body,"agentId"));
        var binding=get(c,"bindings",a);
        var base=binding==null?null:release(c,a,required(binding,"stableReleaseId"));
        var result=J.obj("agentId",a,"stableReleaseId",base==null?null:base.get("releaseId"));
        var actions=result.putObject("allowedActions");
        for(var key:List.of("register","edit","review","apply"))actions.put(key,TeamAccess.allowed(key,"agents",a));
        try{
            var saved=new QualityReleases(q).preview(c,a);
            for(var key:List.of("agentRevision","workflowId","workflowRevision","templateRevision","dependencyDigest"))
                result.set(key,saved.get(key));
            result.set("comparison",QualityVersionDiff.compare(base,saved));
        }catch(ApiError e){
            if(e.status==403||e.status>=500||"AGENT_NOT_FOUND".equals(e.code))throw e;
            result.set("draftError",e.data());
        }
        return result;
    }

    static void decorate(Connection c,QualityRuntime q,ObjectNode body,ObjectNode result,ObjectNode selected)throws SQLException{
        String a=required(body,"agentId");
        if(!a.equals(text(selected,"agentId")))throw missing();
        String stable=text(result,"stableReleaseId"),compare=text(body,"compareTo");
        if(compare.equals("stable"))compare=stable;
        else if(compare.isEmpty())compare=text(selected,"baseReleaseId");
        if(compare.isEmpty()&&!stable.equals(text(selected,"id")))compare=stable;
        var reference=compare.isEmpty()?null:release(c,a,Checks.uuid(compare));
        result.set("comparison",QualityVersionDiff.compare(reference,selected));
        var action=result.putObject("restore").put("allowed",false);
        if(!TeamAccess.allowed("edit","agents",a)){
            action.put("reason","需要此 Agent 的编辑权限。");return;
        }
        if(!selected.path("id").equals(result.path("previousStableReleaseId"))){
            action.put("reason","只可从审批记录与生效回执完整的上一稳定版创建恢复候选。");return;
        }
        try{
            var binding=QualityStore.require(c,"bindings",a);
            var base=release(c,a,stable);
            String token=restoreDigest(c,q,binding,base,selected);
            action.put("allowed",true).put("dependencyDigest",token);
        }catch(ApiError e){
            if(e.status==403||e.status>=500)throw e;
            action.put("reason",e.getMessage()).put("code",e.code);
        }
    }

    private static String restoreDigest(Connection c,QualityRuntime q,ObjectNode binding,ObjectNode base,ObjectNode selected)throws SQLException{
        var anchor=QualityPromotion.stable(c,binding);
        if(anchor==null||!anchor.path("baselineReleaseId").equals(selected.path("id"))
                ||!anchor.path("candidateReleaseId").equals(base.path("id")))
            throw new ApiError(409,"RESTORE_NOT_AVAILABLE","可核实的上一稳定版已变更，请重新选择。");
        if(!QualityVersionProof.valid(base)||!QualityVersionProof.valid(selected))
            throw new ApiError(409,"VERSION_MISMATCH","原版本缺少可核对的发布清单，无法创建恢复候选。");
        var graph=(ObjectNode)selected.path("graph");
        Preflight.requireDependencies(c,q.providers(),graph,selected.path("profile"),true);
        if(QualityDrafts.comparison(base,selected).isEmpty())
            throw new ApiError(409,"DRAFT_UNCHANGED","上一稳定版没有可单独恢复的配置变更。");
        // 共享库只固定本次核对的依赖摘要，内容不从旧发布物导入。
        return J.hash(J.arr("restore-v1",binding.get("agentId"),binding.get("revision"),anchor.get("id"),
                base.get("id"),base.get("manifestDigest"),selected.get("id"),selected.get("manifestDigest"),
                KnowledgeReferences.librariesDigest(c,base.path("graph"),graph)));
    }

    public static ObjectNode restore(Connection c,QualityRuntime q,ObjectNode body)throws SQLException{
        String a=Checks.uuid(required(body,"agentId"));
        var binding=QualityStore.require(c,"bindings",a);
        String key=required(body,"baseReleaseId");
        if(!key.equals(text(binding,"stableReleaseId")))throw stale();
        if(!body.path("reason").isTextual()||text(body,"reason").isEmpty()||body.path("reason").asText().length()>2000)
            throw ApiError.invalid("请填写创建恢复候选的原因，最多 2000 字。").at("reason");
        var base=release(c,a,key);
        var selected=release(c,a,Checks.uuid(required(body,"releaseId")));
        var token=restoreDigest(c,q,binding,base,selected);
        if(!token.equals(required(body,"dependencyDigest")))throw stale();
        var copy=J.obj("restoreFromReleaseId",selected.get("id"),"dependencyDigest",token);
        for(String name:List.of("workflowId","workflowRevision","templateRevision","agentRevision","profile","config","graph"))
            copy.set(name,selected.path(name).deepCopy());
        return QualityDrafts.freeze(c,q,base,copy,body,"restore");
    }
}

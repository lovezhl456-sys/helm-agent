package local.modelui.quality.release;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.List;
import local.modelui.core.ApiError;
import local.modelui.core.J;

/** 回归引用的是具体发布物。后续草稿改动不影响它，原图或评测依据发生漂移时禁止继续提审。 */
public final class QualityVersionProof {
    private QualityVersionProof(){}
    private static final List<String> PROOFS=List.of("baselineManifestDigest","candidateManifestDigest",
            "targetStandardDigest","gatePolicyDigest");

    static boolean valid(JsonNode r){
        var manifest=r.path("manifest");
        if(!manifest.isObject()||!r.hasNonNull("graph")||!r.hasNonNull("config")||!r.hasNonNull("profile")
                ||!r.path("releaseId").equals(r.path("id"))||!J.hash(manifest).equals(r.path("manifestDigest").asText()))return false;
        for(String key:List.of("graph","config","profile"))
            if(!J.hash(r.path(key)).equals(manifest.path(key+"Digest").asText()))return false;
        for(String key:List.of("workflowId","workflowRevision","agentRevision","templateRevision","dependencies"))
            if(!manifest.path(key).equals(r.path(key)))return false;
        return true;
    }

    public static void pin(ObjectNode batch,JsonNode base,JsonNode tested){
        if(!valid(base)||!valid(tested))throw new ApiError(409,"VERSION_MISMATCH","发布清单与配置不一致，请核对基线和候选。");
        batch.set("baselineManifestDigest",base.get("manifestDigest"));
        batch.set("candidateManifestDigest",tested.get("manifestDigest"));
        batch.put("targetStandardDigest",J.hash(batch.path("standard")));
        batch.put("gatePolicyDigest",J.hash(batch.path("policy").path("gates")));
    }

    static String issue(JsonNode base,JsonNode tested,JsonNode batch,JsonNode gate){
        // 旧批次没有这些字段，保留原有生效版本的审核路径，不使用当前草稿补写历史摘要。
        if(PROOFS.stream().noneMatch(k->gate.hasNonNull(k)||batch.hasNonNull(k)))return "";
        for(String k:PROOFS)if(!batch.hasNonNull(k)||!batch.get(k).equals(gate.path(k)))
            return "报告和批次的版本摘要不一致，请重新回归。";
        if(!batch.path("agentId").equals(base.path("agentId"))||!batch.path("agentId").equals(tested.path("agentId"))
                ||!batch.path("baselineReleaseId").equals(base.path("id"))||!batch.path("releaseId").equals(tested.path("id"))
                ||!batch.path("targetStandardVersion").equals(gate.path("targetStandardVersion"))
                ||!batch.path("baselineManifestDigest").equals(base.path("manifestDigest"))
                ||!batch.path("candidateManifestDigest").equals(tested.path("manifestDigest"))
                ||!batch.path("targetStandardDigest").asText().equals(J.hash(batch.path("standard")))
                ||!batch.path("gatePolicyDigest").asText().equals(J.hash(batch.path("policy").path("gates")))
                ||!valid(base)||!valid(tested))return "冻结的发布物或评测依据与回归记录不一致，请重新核对。";
        return "";
    }
}

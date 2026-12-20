package local.modelui.quality.data;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.LinkedHashSet;
import java.util.Set;
import java.util.TreeSet;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.persistence.Db;

import static local.modelui.quality.data.RecoveryData.digest;
import static local.modelui.quality.data.RecoveryData.entity;
import static local.modelui.quality.data.RecoveryData.missing;
import static local.modelui.quality.data.RecoveryData.required;
import static local.modelui.quality.data.RecoveryData.section;

/** 巡检发现与人工提交共用修复队列。归属校验、证据检查和去重均在调用方事务内完成。 */
public final class RepairIntake {
    private RepairIntake() {}

    public static void onFinding(Connection c, ObjectNode finding) throws Exception {
        String id = finding.path("findingId").asText(finding.path("id").asText());
        if (id.isBlank()) return;
        String agent = required(finding, "agentId");
        if (lookup(c, agent, id) != null) return;
        if (QualityStore.get(c, "bindings", agent) == null) return;
        var req = QualityStore.get(c, "requests", finding.path("runId").asText());
        if (req == null || !QualityPopulation.eligible(req) ||
                !agent.equals(req.path("agentId").asText())) return;
        enqueue(c, J.obj("agentId",agent,"findingIds",J.arr(id),
            "baseReleaseId",req.get("releaseId"),"evidenceRefs",finding.path("evidenceRefs")));
    }

    public static String lookup(Connection c, String agentId, String findingId) throws SQLException {
        // 先用归属索引限定 Agent。MySQL 直接匹配 JSON 数组，避免相关表函数提前展开空文档。
        String member=Db.mysql(c)?"JSON_CONTAINS(doc,JSON_QUOTE(?),'$.findingIds')":
                "EXISTS (SELECT 1 FROM json_each(doc,'$.findingIds') WHERE value=?)";
        JsonNode row = Db.one(c,"SELECT id FROM quality_repairs WHERE agent_id=? AND "+member+" LIMIT 1",
                              agentId, findingId);
        return row == null ? null : row.path("id").asText();
    }

    public static ObjectNode enqueue(Connection c,ObjectNode b)throws Exception {
        String agent=required(b,"agentId");
        ObjectNode binding=QualityStore.require(c,"bindings",agent);
        String base=b.path("baseReleaseId").asText(binding.path("stableReleaseId").asText());
        var release=QualityStore.require(c,"releases",base);
        if(!agent.equals(release.path("agentId").asText()))throw missing();
        JsonNode ids=b.path("findingIds"), manual=b.path("dependencySelection");
        if(!manual.isMissingNode() && !manual.isObject() && !manual.isArray())throw ApiError.invalid("请选择有效的资源修改。");
        if(ids.size()>50||(!ids.isArray()&&!ids.isMissingNode()))throw ApiError.invalid("请核对问题列表。");
        if(ids.isEmpty()&&manual.isEmpty())throw ApiError.invalid("请选择问题或待升级资源。");
        var policy=PolicySnapshots.get(c,agent);
        var task=entity(agent,"repairId",base,"queued");
        task.put("requestedBy",b.path("_actor").asText("inspection"));
        var cases=task.putArray("cases");
        var findings=task.putArray("findingIds");
        Set<String> runs=new LinkedHashSet<>(), keys=new TreeSet<>();
        for(JsonNode id:ids) {
            var finding=QualityStore.require(c,"findings",id.asText());
            if(!agent.equals(finding.path("agentId").asText()))throw missing();
            RecoveryData.requireContent(finding);
            if(!Set.of("fail","confirmed").contains(finding.path("status").asText())||
                    "reject".equals(finding.path("reviewStatus").asText()))
                throw new ApiError(409,"FINDING_REVIEW_REQUIRED","该问题尚无有效结论，请先核实证据并完成复核。");
            keys.add(id.asText());
            String run=finding.path("runId").asText("");
            if(!run.isBlank())runs.add(run);
            if(!task.has("inspectionId"))task.set("inspectionId",finding.get("inspectionId"));
        }
        keys.forEach(findings::add);
        if(!keys.isEmpty()){
            String key=digest(findings);
            ObjectNode previous=Db.one(c,"SELECT doc FROM quality_repairs WHERE agent_id=? AND json_extract(doc,'$.issueKey')=?",agent,key);
            if(previous!=null)return (ObjectNode) J.parse(previous.get("doc").asText());
            task.put("issueKey",key);
        }
        for(JsonNode sample:b.path("cases"))runs.add(required(sample,"runId"));
        for(String run:runs) {
            ObjectNode r=QualityStore.require(c,"requests",run);
            if(!agent.equals(r.path("agentId").asText()) || !"online".equals(r.path("trafficSource").asText()))throw missing();
            RecoveryData.requireContent(r);
            cases.add(J.obj("runId",run));
        }
        if(cases.isEmpty()){
            var row=Db.one(c,"SELECT id FROM quality_requests WHERE agent_id=? AND state='succeeded' AND json_extract(doc,'$.trafficSource')='online' "+
                    "AND json_extract(doc,'$.contentExpired') IS NULL ORDER BY created_ms DESC,rowid DESC LIMIT 1",agent);
            if(row!=null)cases.add(J.obj("runId",row.get("id")));
        }
        task.put("baseReleaseId",base).put("attempt",1).put("policyRevision",policy.path("revision").asLong());
        task.put("repairMode",section(policy,"repairMode").asText("confirm"));
        task.set("attempts",J.arr());task.set("batchIds",J.arr());
        task.set("evidenceRefs",b.path("evidenceRefs").isArray()?b.get("evidenceRefs"):J.arr());
        if(!manual.isMissingNode())task.set("dependencySelection",manual);
        if(b.hasNonNull("targetStandardVersion"))task.set("targetStandardVersion",b.get("targetStandardVersion"));
        return QualityStore.save(c,"repairs",task);
    }
}

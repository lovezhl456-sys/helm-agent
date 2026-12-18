package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.List;
import java.util.Set;
import static local.modelui.QualityOperations.*;
import static local.modelui.QualityStore.*;

/** 首轮决定会话分组。后续轮次沿用分组，但要重新核对阶段、停流和实际发布物。 */
final class QualityRouting {
    private static final int BUCKET_COUNT = 10_000;

    static ObjectNode route(Connection connection, ObjectNode session, ObjectNode request) throws SQLException {
        if (!"online".equals(text(request, "trafficSource"))) return J.obj();

        String purpose = text(request, "trafficPurpose");
        if (session.hasNonNull("trafficPurpose") && !purpose.equals(text(session, "trafficPurpose"))) {
            throw new ApiError(409, "SESSION_PURPOSE_CHANGED", "接入来源用途已变化，请新建会话。");
        }
        session.put("trafficPurpose", purpose);
        if (!QualityPopulation.eligible(request)) return J.obj();

        String agentId = text(request, "agentId");
        String sessionKey = text(session, "sessionKey");
        var experiment = doc(Db.one(connection,
                "SELECT doc FROM quality_experiments WHERE agent_id=? AND state='active'", agentId));
        if (experiment == null) {
            return monitorPromotedRelease(connection, agentId, sessionKey, request);
        }

        String experimentId = text(experiment, "id");
        ObjectNode assignment = assignment(connection, experimentId, sessionKey);
        if (assignment == null) {
            assignment = firstAssignment(experiment, session, request);
            assignment = save(connection, "assignments", assignment);
        } else {
            // 扩量不能让已经选择了稳定版的会话在半途换组。
            assignment.put("stageId", text(experiment, "currentStageId"));
        }
        return monitorBaseline(connection, experiment, assignment, request);
    }

    private static ObjectNode firstAssignment(JsonNode experiment, JsonNode session, JsonNode request) {
        String experimentId = text(experiment, "id");
        String mode = text(experiment, "routingMode");
        String userId = text(request, "userId");
        ObjectNode row = base(text(request, "agentId"), experimentId, "assigned", "assignmentId");
        row.put("experimentId", experimentId);
        row.put("stageId", text(experiment, "currentStageId"));
        row.put("sessionKey", text(session, "sessionKey"));
        row.put("routingMode", mode);
        row.put("trafficPurpose", text(request, "trafficPurpose"));
        if (!userId.isBlank()) row.put("subjectHash", userHash(experimentId, userId));

        Group group;
        if (session.hasNonNull("lastTurnId")) {
            group = Group.exclude("session_preexisting");
        } else if ("user_hash".equals(mode)) {
            group = byUserId(experiment, userId, row);
        } else {
            group = byUpstreamGroup(experiment, session, request.path("upstreamGroup"), row);
        }

        row.put("arm", group.arm());
        row.put("reason", group.reason());
        row.put("assignedAt", Db.stamp(Db.now()));
        // 未入组与 A 组都由稳定版承接，统计时仍须区分两者。
        String releaseField = "B".equals(group.arm()) ? "candidateReleaseId" : "baselineReleaseId";
        row.set("assignedReleaseId", experiment.get(releaseField));
        return row;
    }

    private record Group(String arm, String reason) {
        static Group exclude(String reason) {
            return new Group("excluded", reason);
        }
    }

    private static Group byUserId(JsonNode experiment, String userId, ObjectNode row) {
        if (userId.isBlank()) return Group.exclude("missing_user_id");
        // 保持旧版哈希输入的顺序和位宽，已上线实验的用户分组才不会漂移。
        String hash = J.hash(J.arr(text(experiment, "id"), text(experiment, "salt"), userId));
        int bucket = (int) (Long.parseLong(hash.substring(0, 8), 16) % BUCKET_COUNT);
        row.put("bucket", bucket);
        return new Group(bucket < experiment.path("activeBps").asInt() ? "B" : "A", "");
    }

    private static Group byUpstreamGroup(JsonNode experiment, JsonNode session, JsonNode group, ObjectNode row) {
        String experimentId = text(experiment, "id");
        String groupKey = text(group, "groupKey");
        String source = text(experiment, "effectSource");
        if (groupKey.isBlank()) return Group.exclude("missing_upstream_group");
        if (!text(group, "experimentId").equals(experimentId)) return Group.exclude("wrong_experiment");
        if (!source.isBlank() && !source.equals(text(session, "sourceSystem"))) return Group.exclude("wrong_source");
        if (!group.hasNonNull("sourceRevision") || !group.path("sourceRevision").equals(experiment.path("sourceRevision"))) {
            return Group.exclude("stale_group");
        }

        // 只有来源与修订都匹配，才可采信上游提供的分组和统计单元。
        String arm = experiment.path("groupMapping").path(groupKey).asText("");
        row.put("groupKey", groupKey);
        row.set("sourceRevision", experiment.get("sourceRevision"));
        String unitId = text(group, "unitId");
        if (!unitId.isBlank()) row.put("subjectHash", J.hash(J.arr(experimentId, unitId)));
        return Set.of("A", "B").contains(arm) ? new Group(arm, "") : Group.exclude("unknown_group");
    }

    private static ObjectNode monitorPromotedRelease(Connection connection, String agentId, String sessionKey,
                                                     JsonNode request) throws SQLException {
        var binding = require(connection, "bindings", agentId);
        var promoted = QualityPromotion.monitor(connection, binding, true);
        if (promoted == null) return J.obj();

        // 晋升后仍要监测风险，后补标识不能让原本未入组的会话产生实验曝光。
        String experimentId = text(promoted, "id");
        var prior = assignment(connection, experimentId, sessionKey);
        boolean excluded = prior != null && "excluded".equals(text(prior, "arm"));
        return J.obj("experimentId", promoted.get("id"), "stageId", promoted.get("currentStageId"),
                "arm", excluded ? "excluded" : "B", "assignedReleaseId", promoted.get("candidateReleaseId"),
                "reason", excluded ? text(prior, "reason") : "promoted", "monitoringOnly", true,
                "subjectHash", userHash(experimentId, text(request, "userId")));
    }

    // 一轮只写一条曝光。实际由稳定版服务的请求仍接受上一代的风险监测。
    private static ObjectNode monitorBaseline(Connection connection, JsonNode experiment, ObjectNode assignment,
                                              JsonNode request) throws SQLException {
        if (!assignment.path("assignedReleaseId").equals(experiment.path("baselineReleaseId"))) return assignment;
        var prior = QualityPromotion.monitor(connection, experiment, false);
        if (prior != null) {
            assignment.set(QualityPromotion.STABLE, prior.get("id"));
            assignment.set(QualityPromotion.STAGE, prior.get("currentStageId"));
            assignment.put("stableSubjectHash", userHash(text(prior, "id"), text(request, "userId")));
        }
        return assignment;
    }

    private static ObjectNode assignment(Connection connection, String experimentId, String sessionKey) throws SQLException {
        String sql = Db.mysql(connection)
                ? "SELECT doc FROM quality_assignments WHERE parent_id=? AND session_key=?"
                : "SELECT doc FROM quality_assignments WHERE parent_id=? AND json_extract(doc,'$.sessionKey')=?";
        return doc(Db.one(connection, sql, experimentId, sessionKey));
    }

    static boolean monitor(JsonNode record) {
        return record.path("monitoringOnly").asBoolean() || "promoted".equals(text(record, "reason"));
    }

    private static String userHash(String experimentId, String userId) {
        return userId.isBlank() ? null : J.hash(J.arr(experimentId, userId));
    }

    static void exposed(Connection connection, ObjectNode request) throws SQLException {
        if (!"online".equals(text(request, "trafficSource"))) return;
        String runId = text(request, "runId");
        JsonNode assignment = request.path("assignment");
        if (get(connection, "exposures", runId) != null) return;

        String experimentId = text(assignment, "experimentId");
        var exposure = J.obj(
                "id", runId, "agentId", request.get("agentId"), "parentId", experimentId.isBlank() ? null : experimentId,
                "runId", runId, "sessionKey", request.get("sessionKey"), "turnId", request.get("turnId"),
                "experimentId", assignment.get("experimentId"), "stageId", assignment.get("stageId"),
                "arm", assignment.get("arm"), "subjectHash", assignment.get("subjectHash"),
                "assignedReleaseId", assignment.get("assignedReleaseId"), "releaseId", request.get("releaseId"),
                "acceptedMs", request.get("acceptedMs"), "executedAt", Db.stamp(Db.now()), "status", "executed");
        exposure.put("monitoringOnly", monitor(assignment));
        exposure.set("reason", assignment.get("reason"));
        for (String key : List.of(QualityPromotion.STABLE, QualityPromotion.STAGE, "stableSubjectHash")) {
            if (assignment.hasNonNull(key)) exposure.set(key, assignment.get(key));
        }
        exposure.set("trafficPurpose", request.get("trafficPurpose"));
        save(connection, "exposures", exposure);
    }

    static boolean stopped(Connection c, String runId) throws SQLException {
        var stoppedExperiment = Db.one(c, """
            SELECT 1 FROM quality_requests r
            JOIN quality_experiments e ON e.id IN (json_extract(r.doc,'$.assignment.experimentId'),
                                                   json_extract(r.doc,'$.assignment.stablePromotionExperimentId'))
            WHERE r.id=? AND e.state IN ('rolled_back','stopped')
              AND (json_extract(r.doc,'$.releaseId')=json_extract(e.doc,'$.candidateReleaseId')
                OR (json_extract(e.doc,'$.baselineStopped') IS NOT NULL
                    AND json_extract(r.doc,'$.releaseId')=json_extract(e.doc,'$.baselineReleaseId')))
            """, runId);
        return stoppedExperiment != null;
    }
}

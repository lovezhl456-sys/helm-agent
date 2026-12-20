package local.modelui.quality.retention;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.List;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import local.modelui.quality.data.EvidenceChanges;
import local.modelui.quality.data.QualityInspectionEvidence;
import local.modelui.quality.data.QualityStore;

import static local.modelui.quality.data.QualityData.doc;
import static local.modelui.quality.data.QualityData.text;
import static local.modelui.quality.data.QualityStore.get;
import static local.modelui.quality.retention.ArchiveRetention.BATCH_SIZE;
import static local.modelui.quality.retention.ArchiveRetention.marks;

/** 巡检原文到期后只保留定位、复核决定以及已核实的证据引用。 */
public final class InspectionRetention {
    private InspectionRetention() {}

    private static ObjectNode fields(JsonNode row, String... names) {
        var out = J.obj();
        for (String key : names) if (row.path(key).isValueNode()) out.set(key, row.get(key));
        return out;
    }

    // 幂等命令只需要证明哪次复核生效。新回执、重复命令与旧记录清理必须使用相同字段。
    public static ObjectNode reviewReceipt(JsonNode response) {
        var receipt = fields(response, "reviewId", "revision");
        receipt.set("effectiveFinding", fields(response.path("effectiveFinding"), "id", "findingId", "inspectionId",
                "agentId", "runId", "itemId", "reviewId", "reviewStatus", "status", "revision", "action"));
        return receipt;
    }

    // 保留业务时点和排序。更新文档修订，已有指标窗口按原请求编号重新核对。
    private static void replaceEvidence(Connection c, String table, ObjectNode row) throws SQLException {
        row.put("revision", row.path("revision").asLong() + 1);
        Db.exec(c, "UPDATE " + QualityStore.table(table) + " SET doc=?,revision=revision+1 WHERE id=?",
                J.json(row), text(row, "id"));
        EvidenceChanges.changed(table, row);
    }

    static void expireEvidence(Connection c, List<String> ids, long now) throws SQLException {
        if (ids.isEmpty()) return;
        String filter = " IN (" + marks(ids.size()) + ")";
        String run = Db.mysql(c) ? "run_id" : "json_extract(doc,'$.runId')";
        for (var row : Db.all(c, "SELECT doc FROM quality_findings WHERE " + run + filter, ids.toArray())) {
            var finding = doc((ObjectNode) row);
            finding.remove(List.of("evidence", "evidenceRefs", "observations", "reason", "description"));
            if (finding.has("reviews")) {
                var history = J.arr();
                for (var review : finding.path("reviews")) {
                    history.add(fields(review, "reviewId", "decision", "reviewer", "at", "previousStatus"));
                }
                finding.set("reviews", history);
            }
            finding.put("contentExpired", true).put("expiredAtMs", now);
            replaceEvidence(c, "findings", finding);
        }

        for (var row : Db.all(c, "SELECT doc FROM quality_inspection_turns WHERE id" + filter, ids.toArray())) {
            var turn = doc((ObjectNode) row);
            if (turn.has("passedItems")) turn.set("passedItems", verifiedItems(turn));
            turn.put("contentExpired", true).put("expiredAtMs", now);
            replaceEvidence(c, "inspection_turns", turn);
            var inspection = get(c, "inspections", text(turn, "parentId"));
            if (inspection != null && inspection.has("lastQuestion")
                    && turn.path("turnId").equals(inspection.path("lastTurnId"))) {
                inspection.remove("lastQuestion");
                replaceEvidence(c, "inspections", inspection);
            }
        }
    }

    // 早期版本可能在 passedItems 中直接保留模型原文，只有核实过的位置可参与历史统计。
    private static ObjectNode verifiedItems(ObjectNode turn) {
        String id = text(turn, "id");
        var passed = J.obj();
        turn.path("passedItems").properties().forEach(entry -> {
            if (!QualityInspectionEvidence.verifiedPass(id, entry.getValue())) return;
            var refs = passed.putArray(entry.getKey());
            for (var item : entry.getValue()) {
                refs.add(fields(item, "runId", "turnId", "message", "index",
                        "nodeId", "edgeId", "callId", "operationId", "outcomeId", "evidenceId"));
            }
        });
        return passed;
    }

    // 兼容已清理运行、但仍保留复核原文的旧库。旧命令可能早于本次七天窗口。
    static boolean expireLegacy(Connection c, long now) throws SQLException {
        var ids = new ArrayList<String>();
        for (var row : Db.all(c, """
                SELECT t.id FROM quality_inspection_turns t JOIN quality_requests r ON r.id=t.id
                 WHERE json_extract(r.doc,'$.contentExpired') IS NOT NULL
                   AND json_extract(t.doc,'$.contentExpired') IS NULL LIMIT %d
                """.formatted(BATCH_SIZE))) ids.add(text(row, "id"));
        expireEvidence(c, ids, now);

        String op = Db.mysql(c) ? "operation_no" : "json_extract(doc,'$.op')";
        var old = Db.all(c, "SELECT doc FROM quality_commands WHERE " + op + "=14 AND ("
                + "json_extract(doc,'$.response.effectiveFinding.reviews') IS NOT NULL OR "
                + "json_extract(doc,'$.response.effectiveFinding.observations') IS NOT NULL OR "
                + "json_extract(doc,'$.response.effectiveFinding.evidence') IS NOT NULL OR "
                + "json_extract(doc,'$.response.effectiveFinding.evidenceRefs') IS NOT NULL OR "
                + "json_extract(doc,'$.response.effectiveFinding.reason') IS NOT NULL) LIMIT " + BATCH_SIZE);
        for (var row : old) {
            var command = doc((ObjectNode) row);
            command.set("response", reviewReceipt(command.path("response")));
            replaceEvidence(c, "commands", command);
        }
        if (Db.mysql(c) || Db.one(c, "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='team_audit'") != null) {
            Db.exec(c, "UPDATE team_audit SET reason='巡检复核' WHERE reason<>'巡检复核' "
                    + "AND object_id LIKE '/api/model-ui/v1/quality/inspections/%/reviews'");
        }
        return old.size() == BATCH_SIZE || ids.size() == BATCH_SIZE;
    }
}

package local.modelui.quality.retention;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import local.modelui.core.HistoryPolicy;
import local.modelui.persistence.Db;

import static local.modelui.quality.data.QualityData.text;
import static local.modelui.quality.retention.ArchiveRetention.BATCH_SIZE;
import static local.modelui.quality.retention.ArchiveRetention.marks;
import static local.modelui.quality.retention.ArchiveRetention.redact;

/** 业务回执的映射、时点与摘要长期可查，原文按首次接收时间到期。 */
public final class OutcomeRetention {
    private static final String[] EVENT_CONTENT = {"payload", "reason", "returnedOperationId"};

    private OutcomeRetention() {}

    static void expireEvidence(Connection c, List<String> runIds, long now) throws SQLException {
        if (runIds.isEmpty()) return;
        redact(c, "outcomes", "parent_id", runIds, now, "queryReason");
        var parents = new ArrayList<String>();
        String sql = "SELECT id FROM quality_outcomes WHERE parent_id IN (" + marks(runIds.size()) + ")";
        for (var row : Db.all(c, sql, runIds.toArray())) parents.add(text(row, "id"));
        for (int i = 0; i < parents.size(); i += BATCH_SIZE) {
            var batch = parents.subList(i, Math.min(i + BATCH_SIZE, parents.size()));
            redact(c, "outcome_events", "parent_id", batch, now, EVENT_CONTENT);
        }
    }

    // 旧版可能在两次清理之间挂上新请求，关联后也不能重置保留期。
    static boolean expireUnmatched(Connection c, long now) throws SQLException {
        var ids = new ArrayList<String>();
        String sql = "SELECT id FROM quality_outcome_events WHERE created_ms<=? "
                + "AND json_extract(doc,'$.contentExpired') IS NULL LIMIT " + BATCH_SIZE;
        for (var row : Db.all(c, sql, now - HistoryPolicy.WINDOW_MS)) ids.add(text(row, "id"));
        redact(c, "outcome_events", "id", ids, now, EVENT_CONTENT);
        return ids.size() == BATCH_SIZE;
    }

    public static void expireEvent(ObjectNode event, long now) {
        event.remove(Arrays.asList(EVENT_CONTENT));
        event.put("contentExpired", true);
        if (!event.has("expiredAtMs")) event.put("expiredAtMs", now);
    }
}

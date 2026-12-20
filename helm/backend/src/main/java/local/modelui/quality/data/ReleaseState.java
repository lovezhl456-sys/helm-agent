package local.modelui.quality.data;

import java.sql.Connection;
import java.sql.SQLException;
import local.modelui.persistence.Db;

/** 同时核对当前实验和已晋升版本的停流记录，防止旧会话在原版本停用后继续执行。 */
public final class ReleaseState {
    private ReleaseState() {}

    public static boolean stopped(Connection c, String runId) throws SQLException {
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

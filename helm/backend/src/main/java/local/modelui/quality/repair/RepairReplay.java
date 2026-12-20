package local.modelui.quality.repair;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;

/** 修复任务仅负责发起和重试回归，批次状态与任务状态在同一事务中更新。 */
public interface RepairReplay {
    ObjectNode automatic(Connection c, ObjectNode repair, ObjectNode candidate) throws Exception;

    void restart(Connection c, ObjectNode repair) throws SQLException;
}

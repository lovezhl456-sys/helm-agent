package local.modelui.execution.trace;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;

/** 运行快照和其关联证据使用相同的保留周期及写事务。 */
public interface RunRetention {
    /** 处理一批到期记录。返回 true 时，由执行器安排下一批。 */
    boolean batch(Connection connection) throws SQLException;

    ObjectNode summary(Connection connection) throws SQLException;
}

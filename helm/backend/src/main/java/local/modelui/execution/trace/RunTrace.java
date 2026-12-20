package local.modelui.execution.trace;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.function.Consumer;

/** 执行器提供请求和节点边界，接入方在这些边界核对版本、记录实际执行和调用证据。 */
public interface RunTrace {
    /** 领取、人工审批和断点放行必须在当前状态变更的事务里重新检查。 */
    boolean stopped(Connection connection, String runId) throws SQLException;

    /** 只有实际开始执行的请求才记录曝光。返回 false 时执行器终止当前请求。 */
    boolean dispatch(String runId, JsonNode profile);

    /** 并行分支分别进入和关闭各自的调用作用域。 */
    CallTrace attach(Consumer<String> cancel, String runId, ObjectNode node, JsonNode profile);
}

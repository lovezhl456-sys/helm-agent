package local.modelui.execution;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;

/**
 * 工作流提交时需要的业务绑定。所有方法都参加本次写事务，不另外提交。
 * 画布直接执行没有会话，但仍要检查全局消息号和工作流持有的资源。
 */
public interface RunBindings {
    record Turn(String agent, String session, long agentRevision) {}

    void checkMessage(Connection c, String key) throws SQLException;

    ObjectNode requirePrevious(Connection c, String key, Turn turn, String input) throws SQLException;

    ObjectNode bindGraph(Connection c, String workflowId, ObjectNode graph, Turn turn) throws SQLException;

    void attachConversation(Connection c, Turn turn, ObjectNode profile) throws SQLException;

    void recordTurn(Connection c, Turn turn, String key, String run) throws SQLException;
}

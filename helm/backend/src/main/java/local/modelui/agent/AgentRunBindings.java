package local.modelui.agent;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.Set;
import local.modelui.access.TeamEvidence;
import local.modelui.execution.RunBindings.Turn;
import local.modelui.execution.RunBindings;
import local.modelui.persistence.Db;
import local.modelui.workflow.AgentScopes;
import local.modelui.workflow.GraphOps;

/** 将 Agent 的资源、会话和消息号约束应用到本次调试提交。 */
public final class AgentRunBindings implements RunBindings {
    @Override
    public void checkMessage(Connection c, String key) throws SQLException {
        if (Db.one(c, "SELECT 1 FROM agent_expired_turns WHERE id=?", key) != null)
            throw Agents.conflict("该消息编号已使用，无法核实原结果。请核对后使用新消息。");
    }

    @Override
    public ObjectNode requirePrevious(Connection c, String key, Turn turn, String input) throws SQLException {
        ObjectNode prior = AgentHistory.previous(c, key, turn.session(), input);
        if (prior == null) throw Agents.conflict("该消息编号已占用。");
        return prior;
    }

    @Override
    public ObjectNode bindGraph(Connection c, String workflowId, ObjectNode graph, Turn turn) throws SQLException {
        if (turn != null) AgentTemplate.checkResources(c, turn.agent(), graph);
        else AgentTemplate.checkWorkflowResources(c, workflowId, graph);

        for (var node : graph.path("nodes")) {
            if ("flowSlot".equals(node.path("type").asText())) {
                AgentTemplate.expandExplicit(c, graph, workflowId == null ? Set.of() : Set.of(workflowId));
                graph = GraphOps.parse(graph);
                break;
            }
        }
        AgentTemplate.prepareRun(c, workflowId, graph, turn != null);
        return graph;
    }

    @Override
    public void attachConversation(Connection c, Turn turn, ObjectNode profile) throws SQLException {
        if (Agents.row(c, turn.agent()).path("revision").asLong() != turn.agentRevision())
            throw Agents.conflict("Agent 已更新，请重新发送。");
        Agents.session(c, turn.agent(), turn.session());
        AgentHistory.ensureWritable(c, turn.session());
        TeamEvidence.checkSession(c, turn.session());
        if (Db.one(c, "SELECT 1 FROM agent_turns t JOIN runs r ON r.id=t.run_id WHERE t.session_id=? AND r.terminal_ms IS NULL",
                turn.session()) != null)
            throw Agents.conflict("上一轮还在执行，请等待结果或取消。");

        profile.set("conversation", AgentHistory.conversation(c, turn.session()));
        AgentScopes.attach(c, profile, "debug:" + turn.session());
    }

    @Override
    public void recordTurn(Connection c, Turn turn, String key, String run) throws SQLException {
        Db.exec(c, "INSERT INTO agent_turns(id,session_id,run_id,agent_revision) VALUES(?,?,?,?)",
                key, turn.session(), run, turn.agentRevision());
    }
}

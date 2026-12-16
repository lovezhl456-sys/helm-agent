package local.modelui;

import java.sql.Connection;
import java.sql.SQLException;

/** 调试回合随运行清理，只保留防重所需的消息号和会话号。线上回合由质量工作台独立管理。 */
final class AgentHistory {
    private AgentHistory() {}

    static void install(Connection c) throws SQLException {
        boolean legacy = Db.one(c, "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='agent_expired_turns'") == null;
        Db.exec(c, """
            CREATE TABLE IF NOT EXISTS agent_expired_turns(
                id TEXT PRIMARY KEY NOT NULL,
                session_id TEXT NOT NULL REFERENCES agent_sessions(id)
            )
            """);
        Db.exec(c, "CREATE INDEX IF NOT EXISTS expired_by_session ON agent_expired_turns(session_id)");
        if (!legacy) return;

        // 旧版没有防重记录。空会话仍有旧变量，或最早留存回合已带上文，均说明历史存在缺口。
        // 无法恢复已丢失的原消息号，以不可用作 UUID 的占位标记隔离该会话，不改动旧变量。
        Db.exec(c, """
            INSERT INTO agent_expired_turns(id,session_id)
            SELECT 'legacy:'||s.id,s.id FROM agent_sessions s
            LEFT JOIN runs r ON r.id=(
                SELECT t.run_id FROM agent_turns t WHERE t.session_id=s.id ORDER BY t.rowid LIMIT 1
            )
            WHERE (r.id IS NULL AND (s.created_ms<=? OR
                EXISTS(SELECT 1 FROM agent_scoped_sessions v WHERE v.scope_key='debug:'||s.id)))
               OR (r.id IS NOT NULL AND CASE WHEN json_valid(r.model_profile_json) THEN
                   json_array_length(r.model_profile_json,'$.conversation')>0
                   OR EXISTS(SELECT 1 FROM json_each(r.model_profile_json,'$.sessionVariables'))
                   ELSE 1 END)
            """, Db.now() - EngineTransitions.RETENTION_MS);
    }

    static void ensureWritable(Connection c, String session) throws SQLException {
        if (Db.one(c,"SELECT 1 FROM agent_expired_turns WHERE session_id=?",session) != null)
            throw new ApiError(409, "SESSION_HISTORY_INCOMPLETE",
                    "调试记录已过期或不完整。请新建会话，重新核对订单和操作。");
    }

    static void checkMessage(Connection c, String message) throws SQLException {
        if (Db.one(c,"SELECT 1 FROM agent_expired_turns WHERE id=?",message) != null)
            throw Agents.conflict("该消息编号已使用，无法核实原结果。请核对后使用新消息。");
    }
}

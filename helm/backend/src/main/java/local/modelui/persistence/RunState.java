package local.modelui.persistence;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import local.modelui.core.ApiError;

/** 运行状态取自调用方的事务。核对派发资格与写入业务占用记录之间不能切换连接。 */
public final class RunState {
    private RunState() {}

    public static ApiError missing() {
        return new ApiError(404, "RUN_NOT_FOUND", "未找到运行，或该运行已过保存期。");
    }

    public static ObjectNode head(Connection c, String run) throws SQLException {
        var row = Db.one(c, "SELECT * FROM runs WHERE id=?", run);
        if (row == null) throw missing();
        return row;
    }

    public static ApiError conflict(String message) {
        return new ApiError(409, "STATE_CONFLICT", message);
    }

    public static void requireRunning(Connection c, String run) throws SQLException {
        ObjectNode state = Db.one(c, "SELECT status FROM runs WHERE id=?", run);
        if (state == null || !"running".equals(state.path("status").asText())) {
            throw conflict("运行状态已经变化。");
        }
    }
}

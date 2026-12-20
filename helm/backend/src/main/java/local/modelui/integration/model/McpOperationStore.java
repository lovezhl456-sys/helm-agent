package local.modelui.integration.model;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.Collection;
import java.util.LinkedHashSet;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import local.modelui.persistence.RunState;
import local.modelui.quality.data.QualityStore;

/**
 * 复用 SQLite 和 MySQL 的持久化命令表。普通命令编号是纯十六进制，MCP 独占 mcp:v1: 前缀，
 * 不归属任何业务 Agent、运行或质检操作号。运行归档不能清除此处的防重凭据。
 * 只存业务键、完整参数和冻结查证条件的摘要，不缓存原请求或回执。
 */
final class McpOperationStore implements AutoCloseable {
    record Key(String id, String digest, String lookup) {}
    record Block(Key key, String state) {}
    private static final String OWNER = "mcp:operations";
    // Helm 的 SQLite 进程锁和 MySQL 单写者栅栏保证每个库只有一个写入进程。
    // 不能按时间猜测旧请求已经完成。仅在进程重启或批次结束后，才处理遗留的占用。
    private static final Set<String> LIVE = ConcurrentHashMap.newKeySet();
    private final String token = UUID.randomUUID().toString();
    private final Set<String> owned = new LinkedHashSet<>();
    private final Db db;
    private final String run;

    McpOperationStore(Db db, String run) {
        this.db = db;
        this.run = run;
    }

    static String lookup(McpRegistry.Tool tool, JsonNode operation, JsonNode statusSchema) {
        // 质量候选可只修改冻结的输入定义，不能只看服务修订号。
        return J.hash(exact(J.arr(tool.server().revision, operation, tool.definition(), statusSchema)));
    }

    static Key key(McpRegistry.Tool tool, JsonNode value, JsonNode args, String lookup) {
        String name = tool.definition().path("name").asText();
        // 字符串 "1" 和数字 1 不能绕过同一个业务键，完整参数仍按真实类型核对。
        String id = "mcp:v1:" + J.hash(J.arr(tool.server().id, name, value.asText()));
        return new Key(id, J.hash(exact(args)), lookup);
    }

    // 常规 JCS 会把小数舍入到双精度。先把数值和字符串分开标记，保留实际派发的十进制精度。
    private static JsonNode exact(JsonNode value) {
        if (value.isNumber()) return J.tree("n:" + value.decimalValue().stripTrailingZeros());
        if (value.isTextual()) return J.tree("s:" + value.textValue());
        if (value.isObject()) {
            var result = J.obj();
            for (var field : value.properties()) result.set(field.getKey(), exact(field.getValue()));
            return result;
        }
        if (value.isArray()) {
            var result = J.arr();
            for (var item : value) result.add(exact(item));
            return result;
        }
        return value;
    }

    private static ObjectNode read(Connection c, String id) throws SQLException {
        var row = QualityStore.get(c, "commands", id);
        if (row != null && (!OWNER.equals(row.path("agentId").asText()) || !id.equals(row.path("id").asText())))
            throw RunState.conflict("业务防重记录无法核实，已停止派发。");
        return row;
    }

    private void take(Connection c, ObjectNode row, String state) throws SQLException {
        row.put("owner", token).put("status", state);
        QualityStore.save(c, "commands", row);
        owned.add(row.path("id").asText());
    }

    Block reserve(Collection<Key> keys) {
        LIVE.add(token);
        return db.tx(c -> {
            RunState.requireRunning(c, run);
            Block blocked = null;
            for (var key : keys) {
                var row = read(c, key.id());
                if (row == null) continue;
                String state = row.path("status").asText();
                boolean active = LIVE.contains(row.path("owner").asText());
                if ("reserved".equals(state) && !active) continue;
                if (!key.digest().equals(row.path("digest").asText())) return new Block(key, "conflict");
                if (active) return new Block(key, "pending");
                boolean sameLookup = key.lookup() != null && key.lookup().equals(row.path("lookup").textValue());
                // 曾经查到「已出票」不能用来确认本次改成的「已退票」。
                if ("verified".equals(state) && !sameLookup) return new Block(key, "unknown");
                if ("confirmed".equals(state) || "verified".equals(state)) {
                    if (blocked == null) blocked = new Block(key, state);
                    continue;
                }
                // 已在派发点后中断的请求，只允许用原修订、原查询绑定核实。绝不重发写操作。
                if (!sameLookup || !Set.of("dispatching", "unknown", "checking").contains(state))
                    return new Block(key, "unknown");
                blocked = new Block(key, "checking");
            }
            if (blocked != null) {
                if ("checking".equals(blocked.state())) take(c, read(c, blocked.key().id()), "checking");
                return blocked;
            }
            // 同一写事务中整批获得占用，任一项冲突都不会留下部分占用。
            for (var key : keys) {
                var row = J.obj("agentId", OWNER, "source", "helm_mcp", "id", key.id(), "digest", key.digest());
                if (key.lookup() != null) row.put("lookup", key.lookup());
                take(c, row, "reserved");
            }
            return null;
        });
    }

    void change(Key key, String from, String to) {
        boolean sending = "dispatching".equals(to);
        db.tx(c -> {
            if (sending) RunState.requireRunning(c, run);
            var row = read(c, key.id());
            if (row == null || !token.equals(row.path("owner").asText()) || !from.equals(row.path("status").asText()))
                throw RunState.conflict("业务操作占用已变化，已停止派发。");
            if (!sending) row.remove("owner");
            QualityStore.save(c, "commands", row.put("status", to));
            return null;
        });
        if (!sending) owned.remove(key.id());
    }

    @Override public void close() {
        // 取消会中断 HTTP 等待。先清除中断标记，避免 MySQL 获取连接时直接退出，清理后再恢复。
        boolean interrupted = Thread.interrupted();
        try {
            if (owned.isEmpty()) return;
            db.tx(c -> {
                for (String id : owned) {
                    var row = read(c, id);
                    if (row == null || !token.equals(row.path("owner").asText())) continue;
                    if ("reserved".equals(row.path("status").asText())) {
                        Db.exec(c,"DELETE FROM quality_commands WHERE id=? AND agent_id=? AND state='reserved'",id,OWNER);
                    } else {
                        row.remove("owner");
                        QualityStore.save(c, "commands", row.put("status", "unknown"));
                    }
                }
                return null;
            });
        } finally {
            LIVE.remove(token);
            if (interrupted) Thread.currentThread().interrupt();
        }
    }
}

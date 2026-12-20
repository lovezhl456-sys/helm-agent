package local.modelui.workflow;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.TreeSet;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.persistence.Db;

/** Agent 的会话快照随运行冻结，成功结束时才提交本轮实际写入。 */
public final class AgentScopes {
    private static final String SCOPE_KEY = "sessionScopeKey";
    private static final String SNAPSHOT = "sessionVariables";
    private static final String WRITES = "_scopeWrites";
    private static final List<String> SCOPES = List.of("system", "session", "message");
    private static final List<String> MERGED = List.of("vars", "system", "session", "message");

    private AgentScopes() {}

    public static void install(Connection c) throws SQLException {
        Db.exec(c, """
            CREATE TABLE IF NOT EXISTS agent_scoped_sessions(
                scope_key TEXT PRIMARY KEY, vars_json TEXT NOT NULL
            )
            """);
    }

    public static void attach(Connection c, ObjectNode profile, String sessionKey) throws SQLException {
        profile.put(SCOPE_KEY, sessionKey);
        profile.set(SNAPSHOT, stored(c, sessionKey));
    }

    private static ObjectNode stored(Connection c, String sessionKey) throws SQLException {
        var row = Db.one(c, "SELECT vars_json FROM agent_scoped_sessions WHERE scope_key=?", sessionKey);
        return row == null ? J.obj() : (ObjectNode) Checks.decoded(row, "vars_json");
    }

    static void initialize(ObjectNode context, JsonNode profile) {
        if (!profile.path(SNAPSHOT).isObject()) return;
        context.set("session", profile.get(SNAPSHOT).deepCopy());
        context.putObject("message");
        context.putObject("system");
    }

    public static void inherit(ObjectNode destination, JsonNode from) {
        for (String key : SCOPES)
            if (from.has(key)) destination.set(key, from.get(key).deepCopy());
        // 进入子流程或重置上下文时，工作流变量和写入序号一起清空。
        if (from.path(WRITES).isObject()) {
            ObjectNode inherited = from.get(WRITES).deepCopy();
            inherited.remove("vars");
            if (!inherited.isEmpty()) destination.set(WRITES, inherited);
        }
    }

    public static void write(ObjectNode context, String scope, String key, JsonNode value, int ordinal) {
        context.withObjectProperty(scope).set(key, value);
        context.withObjectProperty(WRITES).withObjectProperty(scope).put(key, ordinal);
    }

    /** 使用拓扑序写入序号，避免另一支路的旧快照覆盖已写入的值。 */
    static void merge(ObjectNode context, List<JsonNode> parts) {
        var scopes = J.obj();
        var stamps = J.obj();
        for (JsonNode part : parts) {
            for (String scope : MERGED) {
                if (!part.path(scope).isObject()) continue;
                var target = scopes.withObjectProperty(scope);
                var observed = part.path(WRITES).path(scope);
                part.path(scope).properties().forEach(entry -> {
                    String key = entry.getKey();
                    int ordinal = observed.path(key).asInt(-1);
                    int previous = stamps.path(scope).path(key).asInt(-1);
                    // 升级前的在途断点可能没有写入序号。遇到无法证明先后的不同值，禁止擅自覆盖。
                    if (ordinal == previous && target.has(key) && !target.get(key).equals(entry.getValue()))
                        throw new ApiError(422, "SCOPE_ORDER_UNKNOWN", "无法确定变量 " + scope + "." + key + " 的写入顺序，请核对后重新运行。");
                    if (ordinal >= previous) {
                        target.set(key, entry.getValue());
                        if (ordinal >= 0) stamps.withObjectProperty(scope).put(key, ordinal);
                    }
                });
            }
        }
        context.setAll(scopes);
        context.remove(WRITES);
        if (!stamps.isEmpty()) context.set(WRITES, stamps);
    }

    /** 只列出有不同实际写入来源的字段，不把变量内容再写进摘要。 */
    public static String mergeNote(JsonNode graph, List<JsonNode> parts, String note) {
        if (parts.size() < 2) return note;
        var origins = new TreeMap<String, TreeSet<Integer>>();
        for (var part : parts) for (var scope : MERGED)
            for (var field : part.path(WRITES).path(scope).properties())
                origins.computeIfAbsent(scope + "." + field.getKey(), k -> new TreeSet<>()).add(field.getValue().asInt());
        origins.values().removeIf(seq -> seq.size() < 2);
        if (origins.isEmpty()) return note;
        var nodes = GraphOps.order(graph);
        var details = new ArrayList<String>();
        if (!note.isBlank()) details.add(note);
        for (var entry : origins.entrySet()) {
            var writers = entry.getValue().stream().filter(i -> i >= 0 && i < nodes.size())
                    .map(i -> nodes.get(i).path("id").asText()).toList();
            int last = writers.size() - 1;
            if (last > 0) details.add(entry.getKey() + " 采用 " + writers.get(last)
                    + "，覆盖 " + String.join("、", writers.subList(0, last)));
        }
        return String.join(" · ", details);
    }

    public static ObjectNode persist(Connection c, JsonNode profile, List<JsonNode> order, Map<String, JsonNode> values)
            throws SQLException {
        String sessionKey = profile.path(SCOPE_KEY).asText("");
        if (sessionKey.isEmpty()) return J.obj();
        // 只记录冻结图中的写入节点，最后一个是实际提交来源。变量正文保留在原节点回执中。
        ObjectNode sources = J.obj();
        ObjectNode writes = J.obj();
        for (JsonNode node : order) {
            if (!"variable".equals(node.path("type").asText())
                    || !"session".equals(node.path("config").path("scope").asText())) continue;
            JsonNode output = values.get(node.path("id").asText());
            if (output == null) continue;
            String key = GraphOps.field(node, "key");
            writes.set(key, output.path("session").get(key));
            sources.withArray(key).add(node.path("id").asText());
        }
        ObjectNode receipt = J.obj("sessionWrites", sources);
        if (writes.isEmpty()) return receipt;
        ObjectNode complete = stored(c, sessionKey).setAll(writes);
        String json = J.json(complete);
        if (GraphOps.bytes(json) > GraphOps.TEXT_MAX)
            throw new ApiError(422, "DATA_LIMIT", "会话变量合计超过 64 KiB。");
        Db.exec(c, """
            INSERT INTO agent_scoped_sessions(scope_key,vars_json) VALUES(?,?)
            ON CONFLICT(scope_key) DO UPDATE SET vars_json=excluded.vars_json
            """, sessionKey, json);
        return receipt;
    }

    static boolean scopedReference(String path) {
        int dot = path.indexOf('.');
        String root = dot < 0 ? path : path.substring(0, dot);
        return SCOPES.contains(root);
    }

    static boolean root(String path) {
        return SCOPES.contains(path);
    }
}

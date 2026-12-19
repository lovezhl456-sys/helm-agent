package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.*;
import java.nio.charset.StandardCharsets;
import java.sql.*;
import java.util.*;
import org.springframework.stereotype.Service;

@Service
final class Agents {
    private final Db db;
    private final Runs runs;

    Agents(Db db, Runs runs) {
        this.db = db;
        this.runs = runs;
        if (db.engine().equals("mysql")) return;
        db.tx(c -> {
            Db.exec(c, "CREATE TABLE IF NOT EXISTS agents(id TEXT PRIMARY KEY,workflow_id TEXT NOT NULL UNIQUE REFERENCES workflows(id),"
                    + "config TEXT NOT NULL,revision INTEGER NOT NULL,template_revision INTEGER NOT NULL,template_graph TEXT NOT NULL,"
                    + "applied_revision INTEGER NOT NULL,create_hash TEXT NOT NULL,updated_ms INTEGER NOT NULL)");
            Db.exec(c, "CREATE TABLE IF NOT EXISTS agent_graph_bases(workflow_id TEXT PRIMARY KEY REFERENCES workflows(id), graph_json TEXT NOT NULL)");
            Db.exec(c, "INSERT OR IGNORE INTO agent_graph_bases SELECT w.id,w.graph_json FROM agents a "
                    + "JOIN workflows w ON w.id=a.workflow_id WHERE a.applied_revision=w.revision");
            Db.exec(c, "CREATE TABLE IF NOT EXISTS agent_sessions(id TEXT PRIMARY KEY,agent_id TEXT NOT NULL REFERENCES agents(id),"
                    + "opening TEXT NOT NULL,created_ms INTEGER NOT NULL)");
            Db.exec(c, "CREATE INDEX IF NOT EXISTS sessions_by_agent ON agent_sessions(agent_id,created_ms)");
            Db.exec(c, "CREATE INDEX IF NOT EXISTS degraded_events_by_run ON run_events(run_id,node_id) WHERE kind='node.degraded'");
            Db.exec(c, "CREATE TABLE IF NOT EXISTS agent_turns(id TEXT PRIMARY KEY,session_id TEXT NOT NULL REFERENCES agent_sessions(id),"
                    + "run_id TEXT NOT NULL UNIQUE REFERENCES runs(id) ON DELETE CASCADE,agent_revision INTEGER NOT NULL)");
            Db.exec(c, "CREATE INDEX IF NOT EXISTS turns_by_session ON agent_turns(session_id)");
            AgentScopes.install(c);
            AgentHistory.install(c);
            return null;
        });
    }

    static ApiError conflict(String message) {
        return new ApiError(409, "AGENT_CONFLICT", message);
    }

    static ObjectNode row(Connection c, String id) throws SQLException {
        var row = Db.one(c, "SELECT * FROM agents WHERE id=?", Checks.uuid(id));
        if (row == null) throw new ApiError(404, "AGENT_NOT_FOUND", "Agent 不存在。");
        return row;
    }

    private static String text(JsonNode obj, String key, int max, boolean allowEmpty) {
        var value = obj.path(key);
        if (allowEmpty && value.isMissingNode()) return "";
        if (!value.isTextual() || value.asText().length() > max || (!allowEmpty && value.asText().isBlank()))
            throw ApiError.invalid(key + " 需要有效文本，最多 " + max + " 字。");
        return value.asText().strip();
    }

    private static ArrayNode values(JsonNode cfg, String key) {
        var items = cfg.path(key);
        if (items.isMissingNode()) return J.arr();
        if (!items.isArray()) throw ApiError.invalid(key + " 需要列表。");
        if (items.size() > 16)
            throw ApiError.invalid(key + " 已选 " + items.size() + " 项，最多 16 项，超出 " + (items.size() - 16) + " 项。");
        return (ArrayNode) items;
    }

    private static ObjectNode config(Connection c, JsonNode raw, JsonNode previous, JsonNode canvas,
                                     AgentSources frozen) throws SQLException {
        if (!raw.isObject()) throw ApiError.invalid("需要 Agent 配置。");
        var cfg = J.obj("name", text(raw, "name", 100, false), "opening", text(raw, "opening", 2000, true),
                "contentTags", KnowledgeTags.parse(raw.has("contentTags") ? raw.path("contentTags") : previous.path("contentTags")));
        AgentPersona.apply(cfg, raw, previous);
        String model = raw.path("modelId").asText("");
        if (!model.isBlank()) cfg.put("modelId", model);

        cfg.set("libraries", libraries(c, values(raw, "libraries")));
        cfg.set("tools", tools(c, values(raw, "tools")));
        var enabled = values(raw.has("preprocessors") ? raw : previous, "preprocessors");
        if (!enabled.isEmpty()) cfg.set("preprocessors", preprocessors(c, enabled, frozen));
        cfg.set("flows", flowBindings(c, values(raw, "flows"), previous.path("flows"), canvas));
        return cfg;
    }

    private static ArrayNode libraries(Connection c, ArrayNode references) throws SQLException {
        var libraries = J.arr();
        var registered = new HashSet<String>();
        for (JsonNode ref : references) {
            String id = Checks.uuid(ref.asText());
            if (Db.one(c, "SELECT id FROM kb_libraries WHERE id=?", id) == null)
                throw ApiError.invalid("绑定知识库已失效：" + id);
            if (registered.add(id)) libraries.add(id);
        }
        return libraries;
    }

    private static ArrayNode tools(Connection c, ArrayNode references) throws SQLException {
        var tools = J.arr();
        var registered = new HashSet<String>();
        for (JsonNode ref : references) {
            String value = ref.asText();
            String[] pair = value.split("/", 2);
            var server = pair.length == 2 ? Db.one(c, "SELECT tools FROM mcp_servers WHERE id=?", Checks.uuid(pair[0])) : null;
            boolean found = false;
            if (server != null) {
                for (JsonNode tool : J.parse(server.path("tools").asText())) {
                    if (tool.path("name").asText().equals(pair[1])) found = true;
                }
            }
            if (!found) throw ApiError.invalid("所选 MCP 工具已失效：" + value);
            if (registered.add(value)) tools.add(value);
        }
        return tools;
    }

    private static ArrayNode preprocessors(Connection c, ArrayNode enabled, AgentSources frozen) throws SQLException {
        var preprocessors = J.arr();
        var resultKeys = new HashMap<String, String>();
        var workflowIds = new HashSet<String>();
        for (JsonNode ref : enabled) {
            String id = Checks.uuid(ref.asText());
            if (GeneralWorkflows.builtIn(id)) GeneralWorkflows.ensure(c);
            String output = frozen.outputKey(c, id);
            String prior = resultKeys.putIfAbsent(output, id);
            if (!workflowIds.add(id) || prior != null)
                throw GeneralWorkflows.invalid("系统变量 system." + output + " 冲突，请核对前置流程 " + prior + " 与 " + id + "。");
            preprocessors.add(id);
        }
        return preprocessors;
    }

    private static ArrayNode flowBindings(Connection c, ArrayNode requested, JsonNode existing, JsonNode canvas) throws SQLException {
        var previous = new HashMap<String, JsonNode>();
        for (JsonNode flow : existing) previous.put(flow.path("workflowId").asText(), flow);

        // 新绑定按 10 递增。先保留画布编辑和本次全部绑定的优先级，避免先添加的流程抢占后续项。
        var occupied = new HashSet<Integer>();
        for (JsonNode edge : canvas.path("edges")) {
            var route = edge.path("route");
            if ("intent".equals(route.path("kind").asText())) occupied.add(route.path("priority").asInt());
        }
        for (JsonNode flow : requested) {
            JsonNode hint = flow.has("intent") ? flow : previous.get(flow.path("workflowId").asText());
            if (hint != null) occupied.add(hint.path("priority").asInt());
        }

        int freePriority = 10;
        var intents = new HashSet<String>();
        var workflows = new HashSet<String>();
        var bindings = J.arr();
        for (JsonNode flow : requested) {
            String id = Checks.uuid(flow.path("workflowId").asText());
            JsonNode workflow;
            try {
                workflow = Workflows.current(c, id);
            } catch (ApiError error) {
                if (error.status == 404 && previous.containsKey(id))
                    throw conflict("业务流程 " + id + " 已失效，请先替换或解除绑定。原主图未更改。");
                throw error;
            }
            if (GeneralWorkflows.isGeneral(Checks.decoded(workflow, "graph_json")))
                throw GeneralWorkflows.invalid("通用工作流应在 Agent 的前置工作流中启用。");

            // 仅提交工作流 ID 时，沿用已保存的意图、规则和输入模板。
            JsonNode settings = flow.has("intent") ? flow : previous.get(id);
            if (settings == null) {
                while (occupied.contains(freePriority)) freePriority += 10;
                settings = J.obj("workflowId", id, "intent", "flow_" + id, "description", workflow.get("name"), "priority", freePriority);
                occupied.add(freePriority);
            }
            String intent = text(settings, "intent", 100, false);
            if (!workflows.add(id) || intent.equals("other") || !intents.add(intent))
                throw ApiError.invalid("业务流程或意图标识重复，other 为兜底标识。");
            bindings.add(flowBinding(id, intent, settings));
        }
        return bindings;
    }

    private static ObjectNode flowBinding(String id, String intent, JsonNode settings) {
        var priority = settings.path("priority");
        if (!priority.isIntegralNumber() || !priority.canConvertToInt() || priority.asInt() < 1 || priority.asInt() > 9999)
            throw ApiError.invalid("意图优先级必须为 1 到 9999。");
        var binding = J.obj("workflowId", id, "intent", intent, "description", text(settings, "description", 512, true), "priority", priority);
        if (settings.has("inputTemplate")) binding.put("inputTemplate", text(settings, "inputTemplate", 2000, false));
        if (settings.hasNonNull("rule")) {
            var rule = GraphRoutes.normalize(settings.get("rule"), id);
            if (!"rule".equals(rule.path("kind").asText())) throw ApiError.invalid("业务规则应配置为规则边。");
            binding.set("rule", rule);
        }
        return binding;
    }

    ObjectNode template() {
        return db.tx(c -> Workflows.definition(AgentTemplate.ensure(c)));
    }

    ObjectNode list(String query) {
        String term = Checks.keyword(query).toLowerCase(Locale.ROOT);
        return db.read(c -> J.obj("items", Db.all(c,
                "SELECT id,workflow_id AS workflowId,json_extract(config,'$.name') AS name,revision,"
                + "template_revision AS templateRevision,updated_ms AS updatedAt FROM agents "
                + "WHERE instr(lower(json_extract(config,'$.name')),?)>0 ORDER BY updated_ms DESC,id", term)));
    }

    private static ObjectNode view(Connection c, ObjectNode row) throws SQLException {
        var master = Workflows.current(c, AgentTemplate.ID);
        var graph = Workflows.current(c, row.path("workflow_id").asText());
        return J.obj("id", row.get("id"), "config", Checks.decoded(row, "config"), "revision", row.get("revision"),
                "templateId", AgentTemplate.ID, "templateRevision", row.get("template_revision"),
                "latestTemplateRevision", master.get("revision"), "workflowId", graph.get("id"),
                "workflowRevision", graph.get("revision"), "appliedRevision", row.get("applied_revision"),
                "sources", AgentSources.load(c, row).list(c));
    }

    ObjectNode get(String id) {
        return db.read(c -> view(c, row(c, id)));
    }

    ObjectNode save(String id, JsonNode body, boolean create, boolean sync) {
        return save(id, body, create, sync, false);
    }

    ObjectNode save(String id, JsonNode body, boolean create, boolean sync, boolean preview) {
        Checks.uuid(id);
        return db.tx(c -> {
            ObjectNode old = Db.one(c, "SELECT * FROM agents WHERE id=?", id);
            ObjectNode master = AgentTemplate.ensure(c);
            if (!create && old == null) throw new ApiError(404, "AGENT_NOT_FOUND", "Agent 不存在。");
            var previous = old == null ? null : Workflows.current(c, old.path("workflow_id").asText());
            var frozen = AgentSources.load(c, old);
            var selection = body.path("adoptSources");
            frozen.select(c, selection, body.path("config"));
            JsonNode oldConfig = old == null ? J.obj() : Checks.decoded(old, "config");
            JsonNode canvas = previous == null ? J.obj() : Checks.decoded(previous, "graph_json");
            ObjectNode cfg = config(c, body.path("config"), oldConfig, canvas, frozen);

            // 创建重试沿用第一次的身份和工作流，不能因公共模板后来变更而重新生成。
            String digest = body.path("categoryId").asText("").isEmpty() ? J.hash(cfg) : J.hash(J.arr(cfg, body.get("categoryId")));
            if (create && old != null) {
                if (!old.path("create_hash").asText().equals(digest)) throw conflict("该创建编号已被使用。");
                return view(c, old);
            }

            String workflow = create ? UUID.nameUUIDFromBytes(("agent/" + id).getBytes(StandardCharsets.UTF_8)).toString()
                    : old.path("workflow_id").asText();
            long templateRevision = create || sync ? master.path("revision").asLong() : old.path("template_revision").asLong();
            JsonNode base = create || sync ? Checks.decoded(master, "graph_json") : Checks.decoded(old, "template_graph");
            boolean replace = sync && previous != null && body.path("replaceWorkflowRevision").isIntegralNumber()
                    && body.path("replaceWorkflowRevision").asLong() == previous.path("revision").asLong();
            boolean sameConfig = !create && oldConfig.equals(cfg);

            if (!create) {
                if (preview && Checks.positive(body.path("revision")) != old.path("revision").asLong())
                    throw conflict("Agent 已更新，请重新载入。");
                if (!sync && sameConfig && selection.isEmpty()) {
                    if (preview) return AgentSources.preview(old, previous, cfg, (ObjectNode) canvas, templateRevision, selection, false);
                    return view(c, old);
                }
                if (sync && previous.path("revision").asLong() != old.path("applied_revision").asLong() && !replace)
                    throw conflict("主画布已有独立编辑。请先查看，再明确同步当前修订。");
            }

            // 保存未合并的生成图作下一次基线，实际主图另保留编排人在画布上的编辑。
            ObjectNode generated = AgentTemplate.generate(c, base, cfg, workflow, frozen);
            ObjectNode graph = generated;
            if (!create && !replace) {
                var recorded = Db.one(c, "SELECT graph_json FROM agent_graph_bases WHERE workflow_id=?", workflow);
                JsonNode original = recorded != null ? Checks.decoded(recorded, "graph_json")
                        : AgentTemplate.generate(c, Checks.decoded(old, "template_graph"), oldConfig, workflow);
                graph = AgentGraphEdits.merge(original, canvas, generated);
            }
            GeneralWorkflows.checkPrefix(graph, generated, cfg.path("preprocessors"));
            TeamAccess.graph(graph);
            if (!create && (preview || body.has("previewKey") || !selection.isEmpty())) {
                var comparison = AgentSources.preview(old, previous, cfg, graph, templateRevision, selection, replace);
                if (preview) return comparison;
                if (!comparison.path("previewKey").equals(body.get("previewKey")))
                    throw conflict("主图或来源已变化，请重新预览后确认。");
            }

            // 只在配置、模板、实际画布与已应用修订全部一致时，允许旧修订重试读取上次成功结果。
            if (!create && Checks.positive(body.path("revision")) != old.path("revision").asLong()) {
                boolean applied = sameConfig && old.path("template_revision").asLong() == templateRevision
                        && previous.path("graph_hash").asText().equals(J.hash(graph))
                        && old.path("applied_revision").asLong() == previous.path("revision").asLong();
                if (applied) return view(c, old);
                throw conflict("Agent 已更新，请重新载入。");
            }
            AgentTemplate.write(c, workflow, graph, previous);
            Db.exec(c, "INSERT INTO agent_graph_bases VALUES(?,?) ON CONFLICT(workflow_id) DO UPDATE SET graph_json=excluded.graph_json",
                    workflow, generated);
            long applied = Workflows.current(c, workflow).path("revision").asLong();
            if (create) {
                Db.exec(c, "INSERT INTO agents VALUES(?,?,?,1,?,?,?,?,?)", id, workflow, cfg, templateRevision, base, applied, digest, Db.now());
                ResourceCatalog.onCreate(c, "agents", id, body);
            } else {
                if (!cfg.path("opening").equals(oldConfig.path("opening")))
                    updateEmptySessions(c, id, cfg.path("opening").asText());
                if (!sameConfig || old.path("template_revision").asLong() != templateRevision || old.path("applied_revision").asLong() != applied)
                    Db.exec(c, "UPDATE agents SET config=?,revision=revision+1,template_revision=?,template_graph=?,applied_revision=?,updated_ms=? WHERE id=?",
                            cfg, templateRevision, base, applied, Db.now(), id);
            }
            return view(c, row(c, id));
        });
    }

    private static void updateEmptySessions(Connection c, String agent, String opening) throws SQLException {
        // 历史轮次已过期的会话也不是空会话，保留当时的开场白。
        Db.exec(c, "UPDATE agent_sessions SET opening=? WHERE agent_id=? "
                + "AND NOT EXISTS(SELECT 1 FROM agent_turns t WHERE t.session_id=agent_sessions.id) "
                + "AND NOT EXISTS(SELECT 1 FROM agent_expired_turns x WHERE x.session_id=agent_sessions.id)", opening, agent);
    }

    private static ObjectNode session(Connection c, String agent, String id) throws SQLException {
        var session = Db.one(c, "SELECT s.*,EXISTS(SELECT 1 FROM agent_expired_turns x WHERE x.session_id=s.id) AS read_only "
                + "FROM agent_sessions s WHERE s.id=? AND s.agent_id=?", Checks.uuid(id), Checks.uuid(agent));
        if (session == null) throw new ApiError(404, "SESSION_NOT_FOUND", "找不到这个 Agent 的会话。");
        return session;
    }

    ObjectNode newSession(String agent, String id) {
        return db.tx(c -> {
            var cfg = Checks.decoded(row(c, agent), "config");
            Db.exec(c, "INSERT OR IGNORE INTO agent_sessions VALUES(?,?,?,?)",
                    Checks.uuid(id), agent, cfg.path("opening").asText(), Db.now());
            return sessionView(c, agent, id);
        });
    }

    ObjectNode sessions(String agent) {
        return db.read(c -> {
            row(c, agent);
            var items = Db.all(c, """
                SELECT s.id,s.created_ms AS createdAt,
                       EXISTS(SELECT 1 FROM agent_expired_turns x WHERE x.session_id=s.id) AS readOnly
                FROM agent_sessions s WHERE s.agent_id=? ORDER BY s.created_ms DESC,s.id DESC LIMIT 50
                """, Checks.uuid(agent));
            for (var item : items) ((ObjectNode) item).put("readOnly", item.path("readOnly").asBoolean());
            return J.obj("items", items);
        });
    }

    ObjectNode sessionView(String agent, String id) {
        return db.read(c -> sessionView(c, agent, id));
    }

    private static ObjectNode sessionView(Connection c, String agent, String id) throws SQLException {
        var session = session(c, agent, id);
        var turns = J.arr();
        var rows = Db.all(c, """
            SELECT t.agent_revision,r.*,
                   (SELECT e.payload_json FROM run_events e WHERE e.run_id=r.id AND e.seq=r.last_seq AND e.kind='run.succeeded') AS terminal_receipt,
                   (SELECT count(*) FROM run_events e WHERE e.run_id=r.id AND e.kind='node.degraded') AS degraded_count
            FROM agent_turns t JOIN runs r ON r.id=t.run_id WHERE t.session_id=? ORDER BY t.rowid
            """, session.path("id").asText());
        for (var run : rows) {
            if (TeamAccess.current() != null) TeamAccess.graph(Checks.decoded(run, "graph_json"));
            turns.add(turnView(c, run));
        }
        return J.obj("id", session.get("id"), "agentId", session.get("agent_id"), "opening", session.get("opening"),
                "turns", turns, "createdAt", session.get("created_ms"), "readOnly", session.path("read_only").asBoolean());
    }

    private static ObjectNode turnView(Connection c, JsonNode run) throws SQLException {
        var turn = Runs.summary(run);
        turn.set("question", run.get("input_text"));
        turn.set("agentRevision", run.get("agent_revision"));
        if (run.path("degraded_count").asInt() > 0) turn.set("degradedCount", run.get("degraded_count"));
        turn.set("outputs", Checks.decoded(run, "outputs_json"));
        turn.set("error", Checks.decoded(run, "error_json"));
        if (run.hasNonNull("terminal_receipt")) {
            JsonNode receipt = Checks.decoded(run, "terminal_receipt");
            if (receipt.has("sessionWrites")) turn.set("sessionWrites", receipt.get("sessionWrites"));
        }
        if (!run.hasNonNull("terminal_ms")) {
            turn.set("activeNodes", Db.all(c, "SELECT node_id AS id,node_name AS name,status FROM run_nodes "
                    + "WHERE run_id=? AND status IN ('running','waiting_approval') ORDER BY ordinal", run.path("id").asText()));
        }
        var decision = Db.one(c, "SELECT payload_json FROM run_events WHERE run_id=? AND kind='route.decided' ORDER BY seq LIMIT 1",
                run.get("id").asText());
        if (decision != null) turn.set("decision", Checks.decoded(decision, "payload_json"));
        return turn;
    }

    record Turn(String agent, String session, long agentRevision) {}

    static ObjectNode previous(Connection c, String id, String session, String input) throws SQLException {
        var last = Db.one(c, "SELECT t.session_id,r.* FROM agent_turns t JOIN runs r ON r.id=t.run_id WHERE t.id=?", id);
        if (last == null) return null;
        if (!session.equals(last.path("session_id").asText()) || !input.equals(last.path("input_text").asText()))
            throw conflict("该消息编号已用于其他内容。");
        return Runs.summary(last);
    }

    static void attachConversation(Connection c, Turn turn, ObjectNode profile) throws SQLException {
        if (row(c, turn.agent).path("revision").asLong() != turn.agentRevision) throw conflict("Agent 已更新，请重新发送。");
        session(c, turn.agent, turn.session);
        AgentHistory.ensureWritable(c, turn.session);
        TeamEvidence.checkSession(c, turn.session);
        if (Db.one(c, "SELECT 1 FROM agent_turns t JOIN runs r ON r.id=t.run_id WHERE t.session_id=? AND r.terminal_ms IS NULL",
                turn.session) != null)
            throw conflict("上一轮还在执行，请等待结果或取消。");

        // 倒序选最近六个成功轮次，再按对话顺序发给模型。
        var history = J.arr();
        var rows = Db.all(c, "SELECT r.input_text,r.outputs_json FROM agent_turns t JOIN runs r ON r.id=t.run_id "
                + "WHERE t.session_id=? AND r.status='succeeded' ORDER BY t.rowid DESC LIMIT 6", turn.session);
        for (int i = rows.size() - 1; i >= 0; i--) {
            var run = rows.get(i);
            String response = Checks.decoded(run, "outputs_json").path(0).path("text").asText("");
            history.add(historyMessage("user", run.path("input_text").asText()));
            history.add(historyMessage("assistant", response));
        }
        profile.set("conversation", history);
    }

    private static ObjectNode historyMessage(String role, String content) {
        return J.obj("role", role, "content", content.substring(0, Math.min(content.length(), 1500)));
    }

    Reply send(String agent, String rawSession, JsonNode body) {
        String session = Checks.uuid(rawSession);
        String message = text(body, "message", 12000, false);
        String key = Checks.uuid(body.path("id").asText());
        ObjectNode current = db.read(c -> {
            session(c, agent, session);
            return row(c, agent);
        });
        // 过期会话仍允许按同一个消息编号读回已受理的结果，但不能开启新轮次。
        ObjectNode old = db.read(c -> {
            ObjectNode prior = previous(c, key, session, message);
            if (prior == null) AgentHistory.ensureWritable(c, session);
            return prior;
        });
        if (old != null) return new Reply(200, old);
        var workflow = db.read(c -> Workflows.current(c, current.path("workflow_id").asText()));
        return runs.submit(key, J.obj("workflowId", workflow.get("id"), "workflowRevision", workflow.get("revision"),
                "input", message, "graph", Checks.decoded(workflow, "graph_json")),
                new Turn(agent, session, current.path("revision").asLong()));
    }
}

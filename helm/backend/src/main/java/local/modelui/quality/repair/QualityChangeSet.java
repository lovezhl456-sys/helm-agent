package local.modelui.quality.repair;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.Map;
import java.util.Set;
import local.modelui.agent.AgentPersona;
import local.modelui.agent.AgentTemplate;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.integration.function.Functions;
import local.modelui.integration.http.HttpAssets;
import local.modelui.integration.http.HttpAssetsDefinition;
import local.modelui.integration.model.McpRegistry;
import local.modelui.integration.model.McpToolPolicy;
import local.modelui.knowledge.KnowledgeBatch;
import local.modelui.knowledge.definition.RecallOptions;
import local.modelui.persistence.Db;
import local.modelui.quality.data.QualityStore;
import local.modelui.quality.data.RecoveryData;
import local.modelui.quality.references.KnowledgeReferences;
import local.modelui.quality.release.QualityKnowledgeImpact;
import local.modelui.workflow.GraphOps;
import local.modelui.workflow.GraphRoutes;
import local.modelui.workflow.NodeFields;
import local.modelui.workflow.Workflows;

import static local.modelui.quality.data.RecoveryData.digest;
import static local.modelui.quality.data.RecoveryData.invalidChange;
import static local.modelui.quality.data.RecoveryData.required;
import static local.modelui.quality.data.RecoveryData.stale;

/** 审批前和构建时各自修改一份副本，不保存线上资源。 */
public final class QualityChangeSet {
    private static final int MAX_EDITS = 32;
    final ObjectNode graph;
    final ObjectNode profile;
    final ObjectNode config;
    private final ObjectNode base;
    private final Connection connection;

    QualityChangeSet(Connection connection, ObjectNode base) {
        this.connection = connection;
        this.base = base;
        graph = base.path("graph").deepCopy();
        profile = base.path("profile").isObject() ? base.path("profile").deepCopy() : J.obj();
        config = base.path("config").isObject() ? base.path("config").deepCopy() : J.obj();
    }

    private static void check(boolean ok) {
        if (!ok) throw invalidChange();
    }

    ArrayNode apply(JsonNode supplied) throws Exception {
        check(supplied.isArray() && !supplied.isEmpty() && supplied.size() <= MAX_EDITS);
        ArrayNode changes = J.arr();
        boolean intentChanged = false;
        boolean knowledgeContentChanged = false;

        // 必须按提交顺序定位目标。前一项可能已经替换了子图或升级了工具定义。
        for (JsonNode input : supplied) {
            Edit edit = new Edit(input);
            if (edit.changesKnowledgeContent()) {
                check(!knowledgeContentChanged);
                knowledgeContentChanged = true;
            }
            changes.add(edit.apply());
            intentChanged |= edit.kind.equals("intentEdge");
        }

        verifyPinnedTools(changes);
        if (intentChanged) AgentTemplate.prepareRun(connection, base.path("workflowId").asText(), graph, true);
        GraphOps.parse(graph);
        requirePaths();
        return changes;
    }

    // 同一个服务可以连续改修订、说明和参数，验证和摘要必须使用最终的工具定义。
    private void verifyPinnedTools(ArrayNode changes) {
        for (JsonNode item : changes) {
            if (!"mcp".equals(item.path("objectKind").asText())) continue;
            var pin = profile.path("mcpPinned").path(required(item, "resourceId"));
            JsonNode tool = RecoveryData.toolDefinition(pin, required(item, "toolName"));
            check(tool != null);
            String field = required(item, "fieldPath");
            if (field.equals("revision")) {
                check(pin.path("revision").asLong() == item.path("after").asLong());
            } else {
                check(tool.path(field).equals(item.path("after")));
            }
            var change = (ObjectNode) item;
            change.set("targetRevision", pin.get("revision"));
            change.put("toolDefinitionDigest", digest(tool));
        }
    }

    /** 一次编辑的目标和回执。资源类型决定版本来自哪张表、哪个字段可改。 */
    private final class Edit {
        final JsonNode input;
        final String kind;
        final String edgeId;
        final ObjectNode edge;
        final String nodeType;
        final ObjectNode nodeConfig;
        final JsonNode origin;
        final ObjectNode change;

        String resource;
        String field;
        long revision;
        JsonNode before;
        JsonNode after;

        Edit(JsonNode input) {
            check(input.isObject());
            this.input = input;
            kind = required(input, "objectKind");
            edgeId = input.path("edgeId").asText("");
            resource = input.path("resourceId").asText("");
            field = input.path("fieldPath").asText("");
            if (field.startsWith("config.")) field = field.substring("config.".length());
            if (field.startsWith("route.")) field = field.substring("route.".length());

            // 显式 null 必须拒绝，只有字段缺失时才兼容旧版版本号参数。
            after = input.has("after") ? input.get("after") : input.get("targetRevision");
            if (after == null) after = input.get("version");
            check(after != null && !after.isNull());

            edge = edgeId.isEmpty() ? null : RecoveryData.find(graph.path("edges"), edgeId);
            String id = targetNodeId();
            var node = RecoveryData.node(graph, id);
            check(node != null);
            nodeConfig = (ObjectNode) node.path("config");
            nodeType = node.path("type").asText();
            origin = nodeConfig.path("origin");
            revision = origin.path("revision").asLong(base.path("workflowRevision").asLong());

            change = J.obj("nodeId", id, "nodePath", J.arr(id), "objectKind", kind);
            if (edge != null) change.put("edgeId", edgeId);
            if (origin.isObject()) change.set("origin", origin);
        }

        private String targetNodeId() {
            String id;
            if (!edgeId.isEmpty()) {
                check(edge != null);
                id = edge.path("from").asText();
            } else {
                JsonNode path = input.path("nodePath");
                String leaf = path.isArray() && !path.isEmpty() ? path.path(path.size() - 1).asText() : "";
                id = input.path("nodeId").asText(leaf);
            }
            return id.isEmpty() ? resolveId(kind, resource) : id;
        }

        boolean changesKnowledgeContent() {
            return kind.equals("knowledge") && (input.hasNonNull("chunkId") || field.equals("content"));
        }

        ObjectNode apply() throws Exception {
            switch (kind) {
                case "persona" -> editPersona();
                case "prompt" -> editPrompt();
                case "intentEdge", "ruleEdge" -> editRoute();
                case "workflow" -> editWorkflow();
                case "api" -> editApi();
                case "python" -> editFunction();
                case "mcp" -> editTool();
                case "knowledge" -> editKnowledge();
                default -> throw invalidChange();
            }
            if (input.hasNonNull("sourceRevision") && input.path("sourceRevision").asLong() != revision) throw stale();
            if (resource.isBlank()) resource = origin.path("workflowId").asText(base.path("workflowId").asText());
            change.put("resourceId", resource).put("fieldPath", field).put("sourceRevision", revision);
            change.set("before", before);
            change.set("after", after);
            change.put("beforeRef", digest(change.path("before"))).put("afterRef", digest(after));
            return change;
        }

        private void editPersona() {
            check("answer".equals(nodeConfig.path("agentRole").asText()));
            if (field.isEmpty()) field = "persona";
            check(Set.of("persona", "personaModules").contains(field));
            String original = config.path("persona").asText("");
            before = config.get(field);
            ObjectNode validated = J.obj();
            AgentPersona.apply(validated, J.obj(field, after), config);
            config.remove("personaModules");
            config.setAll(validated);

            String prior = nodeConfig.path("instruction").asText();
            String replacement = validated.path("persona").asText();
            String instruction = original.isEmpty() || !prior.contains(original)
                    ? replacement + "\n" + prior : prior.replace(original, replacement);
            nodeConfig.put("instruction", instruction);
            revision = base.path("agentRevision").asLong(revision);
            resource = base.path("agentId").asText();
        }

        private void editPrompt() {
            check(Set.of("llm", "prompt").contains(nodeType) && Set.of("instruction", "template").contains(field));
            check(nodeConfig.has(field) && after.isTextual() && !after.asText().isBlank());
            change.put("nodeType", nodeType);
            before = nodeConfig.get(field);
            nodeConfig.set(field, after);
        }

        private void editRoute() {
            boolean intent = kind.equals("intentEdge");
            check(edge != null && edge.path("route").path("kind").asText().equals(intent ? "intent" : "rule"));
            Set<String> allowed = intent ? Set.of("priority", "description", "field", "intent")
                                         : Set.of("priority", "op", "field", "value");
            check(allowed.contains(field));
            ObjectNode route = (ObjectNode) edge.path("route");
            before = route.get(field);
            route.set(field, after);
            edge.set("route", GraphRoutes.normalize(route, edgeId));
        }

        private void editWorkflow() throws SQLException {
            if (edge != null) {
                check(Set.of("to", "from", "port").contains(field) && after.isTextual());
                before = edge.get(field);
                edge.set(field, after);
                return;
            }
            String workflowId = origin.path("workflowId").asText("");
            if (resource.isBlank()) resource = workflowId;
            check(Set.of("revision", "workflowRevision", "").contains(field));
            check(!resource.isBlank() && resource.equals(workflowId));
            field = "workflowRevision";
            before = origin.get("revision");
            upgradeWorkflow(resource, after.asLong());
        }

        private void editApi() throws SQLException {
            check("api".equals(nodeType));
            resource = required(nodeConfig, "apiId");
            revision = nodeConfig.path("apiRevision").asLong();
            if (field.isEmpty()) field = "apiRevision";
            switch (field) {
                case "bindings" -> {
                    check(after.isObject());
                    before = nodeConfig.get(field);
                    nodeConfig.set(field, after);
                }
                case "outputs" -> {
                    ObjectNode definition = nodeConfig.has("qualityApiDefinition")
                            ? nodeConfig.get("qualityApiDefinition").deepCopy() : api(connection, resource, revision);
                    before = definition.get("outputs");
                    definition.set("outputs", after);
                    var clean = HttpAssetsDefinition.normalize(definition);
                    definition.set("outputs", clean.get("outputs"));
                    nodeConfig.set("qualityApiDefinition", definition);
                }
                case "apiRevision" -> {
                    var desired = api(connection, resource, after.asLong());
                    String newOrigin = HttpAssetsDefinition.origin(desired.path("url").asText());
                    check(newOrigin.equals(HttpAssetsDefinition.origin(api(connection, resource, revision).path("url").asText())));
                    before = J.tree(revision);
                    nodeConfig.remove("qualityApiDefinition");
                    nodeConfig.put("apiRevision", after.asText());
                }
                default -> throw invalidChange();
            }
        }

        private void editFunction() throws SQLException {
            check("function".equals(nodeType));
            resource = required(nodeConfig, "functionId");
            revision = nodeConfig.path("functionVersion").asLong();
            if (field.isEmpty()) field = "functionVersion";
            if (field.equals("code")) {
                ObjectNode definition = nodeConfig.has("qualityFunctionDefinition")
                        ? nodeConfig.get("qualityFunctionDefinition").deepCopy() : function(connection, resource, revision);
                before = definition.get("code");
                definition.set("code", after);
                nodeConfig.set("qualityFunctionDefinition", Functions.definition(definition));
                return;
            }
            check(field.equals("functionVersion"));
            function(connection, resource, after.asLong());
            before = J.tree(revision);
            nodeConfig.remove("qualityFunctionDefinition");
            nodeConfig.put("functionVersion", after.asText());
        }

        private void editTool() throws SQLException {
            check("llm".equals(nodeType));
            ToolRef tool = findTool(nodeConfig.path("mcpTools"), resource, input.path("toolName").asText(""));
            resource = tool.server();
            change.put("toolName", tool.name());

            var info = profile.path("mcpPinned").path(resource);
            check(info.isObject());
            revision = info.path("revision").asLong();
            var pinned = (ObjectNode) info;
            if (field.isEmpty()) field = "revision";
            if (field.equals("description")) {
                String expected = input.path("expectedToolUse").asText("call");
                check(Set.of("call", "skip").contains(expected));
                change.put("expectedToolUse", expected);
            } else {
                check(!input.hasNonNull("expectedToolUse"));
            }
            if (field.equals("revision")) {
                var next = Db.one(connection, "SELECT endpoint,revision,tools FROM mcp_servers WHERE id=?", resource);
                check(next != null && next.path("revision").asLong() == after.asLong()
                        && next.path("endpoint").equals(pinned.path("endpoint")));
                before = J.tree(revision);
                pinned.put("revision", after.asLong());
                pinned.set("tools", McpRegistry.definitions(J.parse(next.path("tools").asText())));
                ((ObjectNode) profile.path("mcpRevisions")).put(resource, after.asLong());
                return;
            }

            check(Set.of("description", "inputSchema").contains(field));
            if (field.equals("inputSchema")) {
                if (nodeConfig.has("toolPolicy")) {
                    // 工具定义仍须为对象，内部引用与组合约束按派发时的同一规则预检。
                    check("object".equals(after.path("type").asText()));
                    try { McpToolPolicy.checkSchema(after); }
                    catch (ApiError unsupported) { throw invalidChange(); }
                } else NodeFields.checkSchema(RecoveryData.toolInputShape(after));
            }
            ObjectNode chosen = null;
            for (JsonNode definition : pinned.path("tools")) {
                if (tool.name().equals(definition.path("name").asText())) chosen = (ObjectNode) definition;
            }
            check(chosen != null);
            before = chosen.get(field);
            chosen.set(field, after);
            pinned.set("tools", McpRegistry.definitions(pinned.get("tools")));
        }

        private void editKnowledge() throws SQLException {
            check(Set.of("recall", "knowledge").contains(nodeType));
            if (!changesKnowledgeContent()) {
                before = nodeConfig.get(field);
                switch (field) {
                    case "contentTags" -> nodeConfig.set(field, RecallOptions.tags(after));
                    case "topK" -> nodeConfig.put("topK", String.valueOf(RecallOptions.top(after)));
                    case "query" -> {
                        check(after.isTextual());
                        nodeConfig.set(field, after);
                    }
                    default -> throw invalidChange();
                }
                return;
            }
            check(KnowledgeReferences.uses(nodeConfig, resource));
            if (after.hasNonNull("tableImportId")) {
                check(field.equals("content") && (!input.hasNonNull("chunkId") || input.path("tableImport").asBoolean()));
                var batch = KnowledgeBatch.resolve(connection, resource, after);
                check(!batch.changes().isEmpty());
                revision = batch.revision();
                // chunkId 只定位首条变更。发布范围由服务端已核验的整批提交决定。
                change.put("tableImport", true).put("chunkId", batch.changes().get(0).id());
                before = batch.prior();
                after = batch.description(after);
                return;
            }
            editChunk();
        }

        private void editChunk() throws SQLException {
            boolean fresh = !input.hasNonNull("chunkId") || input.path("newFaq").asBoolean();
            if (fresh && input.hasNonNull("chunkId")
                    && Db.one(connection, "SELECT 1 FROM kb_chunks WHERE id=?", required(input, "chunkId")) != null) {
                throw stale();
            }
            var chunk = fresh
                    ? J.obj("id", input.path("chunkId").asText(QualityStore.id()), "kind", "faq", "content", "{}", "revision", 0)
                    : QualityKnowledgeImpact.chunk(connection, resource, required(input, "chunkId"));
            revision = chunk.path("revision").asLong();
            change.put("newFaq", fresh).set("chunkId", chunk.get("id"));
            field = "content";
            before = fresh ? J.obj() : ((ObjectNode) J.parse(chunk.path("content").asText()))
                    .put("active", chunk.path("active").asInt(1) == 1);
            after = QualityKnowledgeImpact.edited(chunk, after);
            if (fresh && !after.path("active").asBoolean()) throw ApiError.invalid("新增 FAQ 须启用后验证检索命中。");
            check(fresh || !before.equals(after));
        }
    }

    private record ToolRef(String server, String name) {}

    /** 兼容 server/tool 和两个独立字段，两种写法同时给出时必须指向同一个已绑定工具。 */
    private static ToolRef findTool(JsonNode bindings, String resource, String name) {
        String[] specified = resource.split("/", 2);
        String server = specified[0];
        if (specified.length == 2) {
            check(!specified[1].isBlank() && (name.isBlank() || name.equals(specified[1])));
            name = specified[1];
        }

        ToolRef found = null;
        for (var binding : bindings) {
            String[] parts = binding.asText().split("/", 2);
            if (parts.length != 2) continue;
            if (!server.isEmpty() && !parts[0].equals(server)) continue;
            if (!name.isEmpty() && !parts[1].equals(name)) continue;
            check(found == null);
            found = new ToolRef(parts[0], parts[1]);
        }
        check(found != null);
        return found;
    }

    private String resolveId(String kind, String resource) {
        for (JsonNode node : graph.path("nodes")) {
            JsonNode nodeConfig = node.path("config");
            boolean match = switch (kind) {
                case "persona", "prompt" -> "answer".equals(nodeConfig.path("agentRole").asText());
                case "knowledge" -> KnowledgeReferences.uses(nodeConfig, resource);
                case "api" -> resource.equals(nodeConfig.path("apiId").asText("-"));
                case "python" -> resource.equals(nodeConfig.path("functionId").asText("-"));
                case "mcp" -> usesTool(nodeConfig.path("mcpTools"), resource);
                case "workflow" -> resource.equals(nodeConfig.path("origin").path("workflowId").asText("-"));
                default -> false;
            };
            if (match) return node.path("id").asText();
        }
        throw invalidChange();
    }

    private static boolean usesTool(JsonNode bindings, String resource) {
        for (var binding : bindings) {
            String ref = binding.asText();
            if (ref.startsWith(resource + "/") || ref.equals(resource)) return true;
        }
        return false;
    }

    private void upgradeWorkflow(String resource, long target) throws SQLException {
        if (Workflows.current(connection, resource).path("revision").asLong() != target) throw stale();

        // 展开器会改写节点集合，因此先收集该流程在主图中的全部实例。
        var entries = new ArrayList<JsonNode>();
        for (var node : graph.path("nodes")) {
            if ("flowInput".equals(node.path("type").asText())
                    && resource.equals(node.path("config").path("origin").path("workflowId").asText())) {
                entries.add(node);
            }
        }
        check(!entries.isEmpty());
        for (var input : entries) replaceInstance(resource, input);
    }

    private void replaceInstance(String resource, JsonNode input) throws SQLException {
        String start = required(input, "id");
        String suffix = "n_" + required(input.path("config").path("origin"), "nodeId");
        check(start.endsWith(suffix) && start.length() > suffix.length());
        String prefix = start.substring(0, start.length() - suffix.length());

        var old = new HashMap<String, JsonNode>();
        Set<String> ancestry = new LinkedHashSet<>(Set.of(required(base, "workflowId")));
        for (var node : graph.path("nodes")) {
            String id = required(node, "id");
            var origin = node.path("config").path("origin");
            if (id.startsWith(prefix)) {
                old.put(id, node);
            } else if ("flowInput".equals(node.path("type").asText()) && node.path("config").hasNonNull("origin")) {
                String part = "n_" + origin.path("nodeId").asText();
                if (id.endsWith(part) && prefix.startsWith(id.substring(0, id.length() - part.length()))) {
                    ancestry.add(required(origin, "workflowId"));
                }
            }
        }

        ObjectNode fresh = J.obj("nodes", J.arr(), "edges", J.arr());
        String[] endpoints = AgentTemplate.expand(connection, fresh, resource, prefix,
                input.path("x").asDouble(), input.path("y").asDouble(), ancestry,
                input.path("config").path("inputTemplate").asText("{{question}}"));
        pinResources(fresh, old);
        reconnect(fresh, old.keySet(), start, prefix + "result", endpoints);
    }

    private void pinResources(ObjectNode fresh, Map<String, JsonNode> old) throws SQLException {
        var toFreeze = J.arr();
        for (var node : fresh.path("nodes")) {
            String id = node.path("id").asText();
            var cfg = (ObjectNode) node.path("config");
            JsonNode previous = old.containsKey(id) ? old.get(id).path("config") : J.obj();

            // 同一 API 沿用旧图绑定。只有新增或切换接口的节点需要重新冻结。
            if (cfg.hasNonNull("apiId")) {
                if (cfg.path("apiId").equals(previous.path("apiId")) && previous.hasNonNull("apiRevision")) {
                    cfg.set("apiRevision", previous.get("apiRevision"));
                    if (previous.hasNonNull("qualityApiDefinition")) {
                        cfg.set("qualityApiDefinition", previous.get("qualityApiDefinition"));
                    }
                } else {
                    toFreeze.add(node);
                }
            }
            if (cfg.hasNonNull("functionId") && previous.hasNonNull("qualityFunctionDefinition")
                    && cfg.path("functionId").equals(previous.path("functionId"))
                    && cfg.path("functionVersion").equals(previous.path("functionVersion"))) {
                cfg.set("qualityFunctionDefinition", previous.get("qualityFunctionDefinition"));
            }
        }
        if (!toFreeze.isEmpty()) HttpAssets.freeze(connection, J.obj("nodes", toFreeze));
    }

    private void reconnect(ObjectNode fresh, Set<String> oldIds, String oldStart, String oldEnd, String[] endpoints) {
        ArrayNode nodes = graph.withArray("nodes");
        ArrayNode edges = graph.withArray("edges");
        for (int i = nodes.size() - 1; i >= 0; i--) {
            if (oldIds.contains(nodes.get(i).path("id").asText())) nodes.remove(i);
        }
        // 仅删掉旧实例的内部边。跨实例的入口和出口要连到新端点，保留原选边规则。
        for (int i = edges.size() - 1; i >= 0; i--) {
            var edge = (ObjectNode) edges.get(i);
            String from = edge.path("from").asText();
            String to = edge.path("to").asText();
            if (oldIds.contains(from) && oldIds.contains(to)) {
                edges.remove(i);
                continue;
            }
            if (to.equals(oldStart)) edge.put("to", endpoints[0]);
            if (from.equals(oldEnd)) edge.put("from", endpoints[1]);
        }
        nodes.addAll(fresh.withArray("nodes"));
        edges.addAll(fresh.withArray("edges"));
    }

    private void requirePaths() {
        Set<String> reached = new HashSet<>();
        for (JsonNode node : GraphOps.order(graph)) {
            String id = node.path("id").asText();
            String type = node.path("type").asText();
            if (!type.equals("start") && !reached.contains(id)) throw invalidChange().node(id);
            Set<String> outlets = new HashSet<>();
            for (var edge : graph.path("edges")) {
                if (!edge.path("from").asText().equals(id)) continue;
                outlets.add(edge.path("port").asText());
                reached.add(edge.path("to").asText());
            }
            if (!type.equals("end") && outlets.isEmpty()) throw invalidChange().node(id);
            if (type.equals("branch") && outlets.size() != 2) throw invalidChange().node(id);
        }
    }

    public static ObjectNode api(Connection connection, String id, long revision) throws SQLException {
        var row = Db.one(connection, "SELECT definition FROM http_asset_versions WHERE id=? AND revision=?", id, revision);
        if (row == null) throw stale();
        return (ObjectNode) Checks.decoded(row, "definition");
    }

    static ObjectNode function(Connection connection, String id, long version) throws SQLException {
        var row = Db.one(connection, "SELECT content FROM function_versions WHERE function_id=? AND version=?", id, version);
        if (row == null) throw stale();
        return (ObjectNode) Checks.decoded(row, "content");
    }

    static ArrayNode upgrades(Connection connection, JsonNode release) throws SQLException {
        ArrayNode result = J.arr();
        for (JsonNode node : release.path("graph").path("nodes")) {
            JsonNode cfg = node.path("config");
            if (cfg.hasNonNull("apiId")) {
                upgrade(connection, result, "api", cfg.path("apiId").asText(), cfg.path("apiRevision").asLong(), node);
            }
            if (cfg.hasNonNull("functionId")) {
                upgrade(connection, result, "python", cfg.path("functionId").asText(), cfg.path("functionVersion").asLong(), node);
            }
            JsonNode origin = cfg.path("origin");
            if (origin.hasNonNull("workflowId") && "flowInput".equals(node.path("type").asText())) {
                upgrade(connection, result, "workflow", origin.path("workflowId").asText(), origin.path("revision").asLong(), node);
            }
            for (var tool : cfg.path("mcpTools")) {
                String[] parts = tool.asText().split("/", 2);
                String server = parts[0];
                long revision = release.path("profile").path("mcpPinned").path(server).path("revision").asLong();
                var change = upgrade(connection, result, "mcp", server, revision, node);
                if (change != null && parts.length == 2) change.put("toolName", parts[1]);
            }
        }
        return result;
    }

    private static ObjectNode upgrade(Connection connection, ArrayNode result, String kind, String id,
                                      long revision, JsonNode node) throws SQLException {
        String sql = switch (kind) {
            case "api" -> "SELECT revision FROM http_asset_heads WHERE id=? AND archived=0";
            case "python" -> "SELECT latest AS revision FROM functions WHERE id=?";
            case "mcp" -> "SELECT revision FROM mcp_servers WHERE id=?";
            default -> "SELECT revision FROM workflows WHERE id=? AND deleted_ms IS NULL";
        };
        var row = Db.one(connection, sql, id);
        if (row == null || row.path("revision").asLong() <= revision) return null;
        ObjectNode change = J.obj("objectKind", kind, "resourceId", id, "sourceRevision", revision,
                "targetRevision", row.get("revision"), "nodeId", node.get("id"));
        result.add(change);
        return change;
    }
}

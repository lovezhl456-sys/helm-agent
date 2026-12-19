package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.*;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.*;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** 模板是工作流管理里的独立画布。只有生成或同步时才绑定资源并展开被引用的工作流。 */
final class AgentTemplate {
    static final String ID = "ae000008-0000-4000-8000-000000000001";
    static final String VERSION = "1";
    private static final String INTENTS = "$AGENT_INTENTS";
    private static final Pattern PLACEHOLDER = Pattern.compile("(\\{\\{[\\s\\p{Z}]*nodes\\.)([A-Za-z0-9_-]+)(?=\\.)");

    private AgentTemplate() {}

    static ObjectNode ensure(Connection c) throws Exception {
        if (Db.one(c, "SELECT id FROM workflows WHERE id=?", ID) == null) {
            try (InputStream input = AgentTemplate.class.getResourceAsStream("/nodes/agent-template.json")) {
                if (input == null) throw new IllegalStateException("缺少 Agent 工作流模板");
                write(c, ID, GraphOps.draft(J.M.readTree(input)), null);
            }
        }
        return Workflows.current(c, ID);
    }

    static void write(Connection c, String id, ObjectNode graph, ObjectNode existing) throws SQLException {
        String hash = J.hash(graph);
        String name = graph.path("name").asText();
        long now = Db.now();
        if (existing == null) {
            Db.exec(c, "INSERT INTO workflows(id,name,revision,graph_json,graph_hash,create_hash,created_ms,updated_ms) VALUES(?,?,1,?,?,?,?,?)",
                    id, name, graph, hash, hash, now, now);
        } else if (!hash.equals(existing.path("graph_hash").asText())) {
            Db.exec(c, "UPDATE workflows SET name=?,graph_json=?,graph_hash=?,updated_ms=?,revision=revision+1 WHERE id=?",
                    name, graph, hash, now, id);
        }
    }

    private static ApiError bad(String message) {
        return new ApiError(422, "AGENT_TEMPLATE_INVALID", message);
    }

    static String prefix(String id) {
        return "w" + UUID.nameUUIDFromBytes(id.getBytes(StandardCharsets.UTF_8)).toString().replace("-", "").substring(0, 16) + "_";
    }

    static ObjectNode generate(Connection c, JsonNode template, JsonNode config, String owner) throws SQLException {
        return generate(c, template, config, owner, new AgentSources(J.obj(), J.obj()));
    }

    static ObjectNode generate(Connection c, JsonNode template, JsonNode config, String owner, AgentSources frozen) throws SQLException {
        ObjectNode graph = GraphOps.parse(template);
        var roles = templateRoles(graph, config);
        requireParallelJoin(graph, roles.get("resources"), roles.get("intent"));
        bindResources(roles, config);
        graph.put("name", config.path("name").asText() + " · Agent");

        var ancestry = new LinkedHashSet<>(List.of(owner, ID));
        expandBindings(c, graph, roles.get("flow"), config.path("flows"), ancestry, frozen);
        expandExplicit(c, graph, ancestry, frozen);
        GeneralWorkflows.prepend(c, graph, config, ancestry, frozen);
        // 独立工作流的切模和工具执行要求不随子图进入 Agent。仅清理展开副本。
        for (var node : graph.path("nodes")) {
            if ("llm".equals(node.path("type").asText()))
                ((ObjectNode) node.path("config")).remove(List.of("toolCallMode", "backupModelId", "toolPolicy"));
        }
        return GraphOps.parse(graph);
    }

    private static Map<String, ObjectNode> templateRoles(ObjectNode graph, JsonNode config) {
        var roles = new HashMap<String, ObjectNode>();
        Set<String> selectedFlows = new HashSet<>();
        config.path("flows").forEach(flow -> selectedFlows.add(flow.path("workflowId").asText()));
        for (JsonNode node : graph.path("nodes")) {
            // 只有服务端展开的子流程才有来源，不能把模板里的标记带入授权基线。
            var fields = (ObjectNode) node.path("config");
            fields.remove("origin");
            String role = fields.path("agentRole").asText("");
            if ("flowSlot".equals(node.path("type").asText()) && !"flow".equals(role))
                requireSelected(selectedFlows, fields.path("workflowId").asText(), "业务流程", node.path("id").asText());
            if (!role.isEmpty() && roles.putIfAbsent(role, (ObjectNode) node) != null)
                throw bad("模板绑定位置重复：" + role);
        }
        var required = Map.of("intent", "llm", "answer", "llm", "resources", "recall", "flow", "flowSlot");
        for (var entry : required.entrySet()) {
            var node = roles.get(entry.getKey());
            if (node == null || !node.path("type").asText().equals(entry.getValue()))
                throw bad("模板缺少正确的绑定位置：" + entry.getKey());
        }
        return roles;
    }

    private static void bindResources(Map<String, ObjectNode> roles, JsonNode config) {
        var intent = (ObjectNode) roles.get("intent").path("config");
        if (!intent.path("instruction").asText().contains(INTENTS))
            throw bad("意图节点的系统提示词须含 $AGENT_INTENTS。");

        var answer = (ObjectNode) roles.get("answer").path("config");
        String instruction = answer.path("instruction").asText();
        if (!instruction.contains("$AGENT_PERSONA")) throw bad("答复节点的系统提示词须含 $AGENT_PERSONA。");
        answer.put("instruction", instruction.replace("$AGENT_PERSONA", config.path("persona").asText()));
        if (!config.path("tools").isEmpty()) answer.set("mcpTools", config.path("tools").deepCopy());
        else answer.remove("mcpTools");
        if (config.hasNonNull("modelId") && !config.path("modelId").asText().isBlank()) {
            answer.set("modelId", config.get("modelId"));
            intent.set("modelId", config.get("modelId"));
        }

        var recall = (ObjectNode) roles.get("resources").path("config");
        recall.set("libraries", config.path("libraries").deepCopy());
        if (recall.path("contentTags").isEmpty()) recall.set("contentTags", config.path("contentTags").deepCopy());
    }

    private static boolean isBindingEdge(JsonNode edge) {
        var route = edge.path("route");
        return "intent".equals(route.path("kind").asText()) && "$binding".equals(route.path("intent").asText());
    }

    private record SlotEdges(List<JsonNode> incoming, List<JsonNode> outgoing) {
        void connect(ArrayNode edges, JsonNode binding, String namespace, String entry, String exit) {
            for (JsonNode edge : incoming) {
                ObjectNode copy = edge.deepCopy();
                String edgeId = edge.path("id").asText();
                copy.put("id", namespace + edgeId).put("to", entry);
                if (isBindingEdge(copy)) {
                    var route = (ObjectNode) copy.path("route");
                    route.put("intent", binding.path("intent").asText());
                    route.put("priority", binding.path("priority").asInt());
                    route.put("description", binding.path("description").asText());
                    if (binding.has("rule")) {
                        ObjectNode rule = copy.deepCopy();
                        rule.put("id", namespace + "rule_" + edgeId);
                        rule.set("route", binding.get("rule"));
                        edges.add(rule);
                    }
                }
                edges.add(copy);
            }
            for (JsonNode edge : outgoing) {
                ObjectNode copy = edge.deepCopy();
                copy.put("id", namespace + edge.path("id").asText()).put("from", exit);
                edges.add(copy);
            }
        }
    }

    private static SlotEdges detachSlot(ArrayNode edges, String slotId) {
        List<JsonNode> incoming = new ArrayList<>();
        List<JsonNode> outgoing = new ArrayList<>();
        // 逆序摘边也决定了生成图的连线顺序。保持次序，避免无关改动改变图摘要。
        for (int i = edges.size() - 1; i >= 0; i--) {
            var edge = edges.get(i);
            if (slotId.equals(edge.path("to").asText())) incoming.add(edges.remove(i));
            else if (slotId.equals(edge.path("from").asText())) outgoing.add(edges.remove(i));
        }
        for (var edge : incoming) {
            if (!edge.has("route")) throw bad("业务流程入口应通过规则或意图边选择。");
        }
        if (incoming.stream().noneMatch(AgentTemplate::isBindingEdge) || outgoing.isEmpty())
            throw bad("流程绑定位置须有意图入线和出线。");
        return new SlotEdges(incoming, outgoing);
    }

    private static void removeSlot(ArrayNode nodes, JsonNode slot) {
        for (int i = 0; i < nodes.size(); i++) {
            if (nodes.get(i).equals(slot)) {
                nodes.remove(i);
                return;
            }
        }
    }

    private static void expandBindings(Connection c, ObjectNode graph, JsonNode slot, JsonNode flows,
                                       Set<String> ancestry, AgentSources frozen) throws SQLException {
        ArrayNode edges = (ArrayNode) graph.get("edges");
        ArrayNode nodes = (ArrayNode) graph.get("nodes");
        SlotEdges connections = detachSlot(edges, slot.path("id").asText());
        removeSlot(nodes, slot);

        int templateSize = nodes.size();
        double slotX = slot.path("x").asDouble();
        double laneY = slot.path("y").asDouble();
        double right = slotX;
        String defaultInput = slot.path("config").path("inputTemplate").asText("{{question}}");
        for (JsonNode binding : flows) {
            int before = nodes.size();
            String id = binding.path("workflowId").asText();
            String namespace = prefix(id);
            String input = binding.path("inputTemplate").asText(defaultInput);
            // 已固定的来源优先恢复旧快照。只有新增或显式采用的流程才从当前工作流展开。
            var group = frozen.restore(graph, id, namespace, slotX, laneY, input);
            if (group == null) group = expand(c, graph, id, namespace, slotX, laneY, ancestry, input);
            for (int i = before; i < nodes.size(); i++) {
                var added = nodes.get(i);
                right = Math.max(right, added.path("x").asDouble());
                laneY = Math.max(laneY, added.path("y").asDouble());
            }
            laneY += 180;
            connections.connect(edges, binding, namespace, group[0], group[1]);
        }
        // 只移动槽位右侧的原模板节点，保留刚刚展开的子图坐标。
        for (int i = 0; i < templateSize; i++) {
            var node = (ObjectNode) nodes.get(i);
            double x = node.path("x").asDouble();
            if (x > slotX) node.put("x", x + right - slotX);
        }
    }

    private static String intentOptions(JsonNode graph, String intentNode) {
        var choices = new LinkedHashMap<String, String>();
        var pending = new ArrayDeque<String>();
        var seen = new HashSet<String>();
        pending.add(intentNode);
        while (!pending.isEmpty()) {
            String source = pending.removeFirst();
            if (!seen.add(source)) continue;
            for (var edge : graph.path("edges")) {
                if (!source.equals(edge.path("from").asText())) continue;
                var route = edge.path("route");
                if ("intent".equals(route.path("kind").asText())) {
                    String id = route.path("intent").asText();
                    choices.putIfAbsent(id, route.path("description").asText(id));
                } else if (!edge.has("route") && "next".equals(edge.path("port").asText())) {
                    // 汇合与选边之间可以有分流函数和变量节点。遇到路由边即停在本层。
                    pending.addLast(edge.path("to").asText());
                }
            }
        }
        var options = J.arr();
        choices.forEach((id, description) -> options.add(J.obj("id", id, "description", description)));
        return J.json(options);
    }

    /** 保存的画布保留提示词模板，只在本次运行的快照内展开当时的意图边。 */
    static void prepareRun(Connection c, String workflow, ObjectNode graph, boolean agentChat) throws SQLException {
        ObjectNode rootIntent = null;
        ObjectNode rootRecall = null;
        boolean hasIntent = false;
        for (JsonNode node : graph.path("nodes")) {
            var fields = node.path("config");
            String role = fields.path("agentRole").asText();
            if ("intent".equals(role)) hasIntent = true;
            if (fields.has("origin")) continue;
            if ("intent".equals(role)) rootIntent = (ObjectNode) node;
            if ("resources".equals(role)) rootRecall = (ObjectNode) node;
        }
        if (agentChat && (rootIntent == null || rootRecall == null)) throw bad("Agent 主图须保留知识召回与意图识别。");
        if (!hasIntent) return;
        var owner = workflow == null ? null : Db.one(c, "SELECT template_graph,config FROM agents WHERE workflow_id=?", workflow);
        if (agentChat) requireParallelJoin(graph, rootRecall, rootIntent);

        for (JsonNode node : graph.path("nodes")) {
            ObjectNode fields = (ObjectNode) node.path("config");
            if (!"intent".equals(fields.path("agentRole").asText())) continue;
            String prompt = fields.path("instruction").asText();
            String options = intentOptions(graph, node.path("id").asText());
            if (!prompt.contains(INTENTS) && owner != null && !fields.has("origin"))
                prompt = restoreIntentMarker(prompt, Checks.decoded(owner, "template_graph"));
            fields.put("instruction", prompt.contains(INTENTS)
                    ? prompt.replace(INTENTS, options) : prompt + "\n本轮画布的候选意图：" + options);
        }
    }

    // 旧主图保存的是意图数组。仅在模板前后文都吻合时恢复占位符，避免改写用户自定义提示词。
    private static String restoreIntentMarker(String prompt, JsonNode templateGraph) {
        for (JsonNode node : templateGraph.path("nodes")) {
            JsonNode fields = node.path("config");
            if (!"intent".equals(fields.path("agentRole").asText())) continue;
            String template = fields.path("instruction").asText();
            int marker = template.indexOf(INTENTS);
            if (marker < 0) continue;
            String prefix = template.substring(0, marker);
            String suffix = template.substring(marker + INTENTS.length());
            if (!prompt.startsWith(prefix) || !prompt.endsWith(suffix) || prompt.length() < prefix.length() + suffix.length())
                continue;
            String old = prompt.substring(prefix.length(), prompt.length() - suffix.length()).strip();
            if (old.startsWith("[") && old.endsWith("]")) prompt = template;
        }
        return prompt;
    }

    static void checkWorkflowResources(Connection c, String workflow, JsonNode graph) throws SQLException {
        if (workflow == null) return;
        var owner = Db.one(c, "SELECT id FROM agents WHERE workflow_id=?", workflow);
        if (owner != null) checkResources(c, owner.path("id").asText(), graph);
    }

    static void checkManagedPrefix(Connection c, String workflow, JsonNode graph) throws SQLException {
        var bound = Db.one(c, "SELECT a.config,b.graph_json AS baseline FROM agents a "
                + "LEFT JOIN agent_graph_bases b ON b.workflow_id=a.workflow_id WHERE a.workflow_id=?", workflow);
        if (bound == null) return;
        var selected = Checks.decoded(bound, "config").path("preprocessors");
        if (selected.isEmpty()) return;
        if (!bound.hasNonNull("baseline")) throw bad("Agent 缺少前置流程生成基线，请先同步主图。");
        GeneralWorkflows.checkPrefix(graph, Checks.decoded(bound, "baseline"), selected);
    }

    static void checkResources(Connection c, String agent, JsonNode graph) throws SQLException {
        var owner = Agents.row(c, agent);
        JsonNode bound = Checks.decoded(owner, "config");
        Set<String> libraries = new HashSet<>(), tools = new HashSet<>(), flows = new HashSet<>();
        bound.path("libraries").forEach(ref -> libraries.add(ref.asText()));
        bound.path("tools").forEach(ref -> tools.add(ref.asText()));
        bound.path("flows").forEach(ref -> flows.add(ref.path("workflowId").asText()));

        // 只认可上一次服务端生成的节点实例。不要取业务流程最新修订替换已固定的快照。
        String workflow = owner.path("workflow_id").asText();
        var saved = Db.one(c, "SELECT graph_json FROM agent_graph_bases WHERE workflow_id=?", workflow);
        JsonNode template = Checks.decoded(owner, "template_graph");
        JsonNode baseline = saved != null ? Checks.decoded(saved, "graph_json") : generate(c, template, bound, workflow);
        GeneralWorkflows.checkPrefix(graph, baseline, bound.path("preprocessors"));

        Set<String> namespaces = new HashSet<>();
        for (String flow : flows) namespaces.add(prefix(flow));
        bound.path("preprocessors").forEach(ref -> namespaces.add(prefix(ref.asText())));
        for (var slot : template.path("nodes")) {
            String target = slot.path("config").path("workflowId").asText();
            if ("flowSlot".equals(slot.path("type").asText()) && flows.contains(target))
                namespaces.add(prefix(slot.path("id").asText() + target));
        }

        Map<String, JsonNode> inherited = new HashMap<>();
        for (var node : baseline.path("nodes")) {
            if (node.path("config").has("origin")) inherited.put(node.path("id").asText(), node);
        }
        for (JsonNode node : graph.path("nodes")) {
            var fields = node.path("config");
            String id = node.path("id").asText();
            JsonNode original = inherited.get(id);
            if (fields.has("origin") || original != null) {
                if (namespaces.stream().noneMatch(id::startsWith))
                    throw bad("此节点不属于 Agent 绑定的业务流程。").node(id);
                checkOrigin(node, original);
                continue;
            }
            for (JsonNode ref : fields.path("mcpTools")) requireSelected(tools, ref.asText(), "MCP 工具", id);
            for (JsonNode ref : fields.path("libraries")) requireSelected(libraries, ref.asText(), "知识库", id);
            if (fields.hasNonNull("libraryId")) requireSelected(libraries, fields.path("libraryId").asText(), "知识库", id);
            if ("flowSlot".equals(node.path("type").asText()))
                requireSelected(flows, fields.path("workflowId").asText(), "业务流程", id);
        }
    }

    private static void checkOrigin(JsonNode node, JsonNode original) {
        String id = node.path("id").asText();
        var fields = node.path("config");
        if (original == null || !node.path("type").equals(original.get("type")) || !fields.has("origin"))
            throw bad("节点来源与 Agent 生成的子流程不一致，请重新绑定流程。").node(id);
        var prior = original.path("config");
        for (String key : List.of("workflowId", "revision", "nodeId")) {
            if (!prior.path("origin").path(key).asText().equals(fields.path("origin").path(key).asText()))
                throw bad("节点来源或修订与已绑定的子流程不一致。").node(id);
        }
        // 允许修改布局、提示词和删减工具。新增或替换资源必须在来源流程中完成，再由 Agent 重新绑定。
        for (String key : List.of("mcpTools", "libraries")) {
            var allowed = new HashSet<String>();
            prior.path(key).forEach(ref -> allowed.add(ref.asText()));
            for (var ref : fields.path(key)) requireSelected(allowed, ref.asText(), "子流程资源", id);
        }
        for (String key : List.of("libraryId", "apiId", "functionId", "functionVersion", "workflowId", "systemKey", "requiredSystemKeys")) {
            if (!fields.path(key).equals(prior.path(key))) throw bad("请在原业务流程中修改资源并重新绑定。").node(id);
        }
    }

    private static void requireSelected(Set<String> selected, String value, String kind, String node) {
        if (!selected.contains(value)) throw bad("请先在 Agent 中绑定" + kind + "：" + value).node(node);
    }

    private static void requireParallelJoin(JsonNode graph, JsonNode recall, JsonNode intent) {
        String group = recall.path("config").path("parallelGroup").asText("");
        if (group.isEmpty() || !group.equals(intent.path("config").path("parallelGroup").asText()))
            throw bad("召回和意图节点须属于同一并行组。");

        String recallId = recall.path("id").asText();
        String intentId = intent.path("id").asText();
        Set<String> recallInputs = new HashSet<>(), intentInputs = new HashSet<>();
        Set<String> recallOutputs = new HashSet<>(), intentOutputs = new HashSet<>();
        for (var edge : graph.path("edges")) {
            String from = edge.path("from").asText(), to = edge.path("to").asText();
            if (recallId.equals(to) || intentId.equals(to)) {
                if (edge.has("route")) throw bad("召回与意图识别必须有普通入线。");
                (recallId.equals(to) ? recallInputs : intentInputs).add(from);
            }
            if (recallId.equals(from)) recallOutputs.add(to);
            if (intentId.equals(from)) intentOutputs.add(to);
        }
        if (recallInputs.size() != 1 || !recallInputs.equals(intentInputs)
                || recallOutputs.size() != 1 || !recallOutputs.equals(intentOutputs))
            throw bad("召回、意图须从同一节点并行启动，并连接同一个汇合节点。");

        String start = recallInputs.iterator().next();
        String join = recallOutputs.iterator().next();
        boolean startOk = false, joinOk = false;
        for (var node : graph.path("nodes")) {
            if (node.path("id").asText().equals(start)) {
                String type = node.path("type").asText();
                startOk = "start".equals(type) || GeneralWorkflows.JOIN.equals(start) && "prompt".equals(type)
                        && !node.path("config").path("requiredSystemKeys").isEmpty();
            }
            if (node.path("id").asText().equals(join)) joinOk = node.path("type").asText().equals("converge");
        }
        var branches = Set.of(recallId, intentId);
        for (var edge : graph.path("edges")) {
            String from = edge.path("from").asText(), to = edge.path("to").asText();
            if ((from.equals(start) && !branches.contains(to)) || (to.equals(join) && !branches.contains(from)))
                throw bad("模板的入口只启动知识召回和意图识别，决策在两路汇合后进行。");
        }
        if (!startOk || !joinOk) throw bad("模板须从开始节点启动两路，并汇入汇合节点。");
    }

    /** 普通业务画布也可引用其他工作流，生成时固定其修订并递归展开。 */
    static void expandExplicit(Connection c, ObjectNode graph, Set<String> ancestors) throws SQLException {
        expandExplicit(c, graph, ancestors, null);
    }

    private static void expandExplicit(Connection c, ObjectNode graph, Set<String> ancestors, AgentSources frozen) throws SQLException {
        ArrayNode nodes = (ArrayNode) graph.get("nodes"), edges = (ArrayNode) graph.get("edges");
        List<JsonNode> slots = new ArrayList<>();
        for (JsonNode node : nodes) {
            if ("flowSlot".equals(node.path("type").asText())) slots.add(node);
        }
        for (JsonNode slot : slots) {
            String slotId = slot.path("id").asText();
            String target = slot.path("config").path("workflowId").asText("");
            if (target.isEmpty()) throw bad("请先为「" + slot.path("name").asText() + "」选择业务工作流。").node(slotId);
            String namespace = prefix(slotId + target);
            String input = slot.path("config").path("inputTemplate").asText("{{question}}");
            double x = slot.path("x").asDouble(), y = slot.path("y").asDouble();
            String[] group = frozen == null ? null : frozen.restore(graph, target, namespace, x, y, input);
            if (group == null) group = expand(c, graph, target, namespace, x, y, ancestors, input);
            for (var item : edges) {
                var edge = (ObjectNode) item;
                if (slotId.equals(edge.path("to").asText())) edge.put("to", group[0]);
                if (slotId.equals(edge.path("from").asText())) edge.put("from", group[1]);
            }
            removeSlot(nodes, slot);
            renameReferences(graph, Map.of(slotId, group[1]));
        }
    }

    static String[] expand(Connection c, ObjectNode dest, String ref, String ns, double x, double y,
                           Set<String> ancestors, String inputTemplate) throws SQLException {
        return expand(c, dest, ref, ns, x, y, ancestors, inputTemplate, false);
    }

    static String[] expandGeneral(Connection c, ObjectNode dest, String ref, String ns, double x, double y,
                                  Set<String> ancestors) throws SQLException {
        return expand(c, dest, ref, ns, x, y, ancestors, "{{question}}", true);
    }

    private static String[] expand(Connection c, ObjectNode dest, String ref, String ns, double x, double y,
                                   Set<String> ancestors, String inputTemplate, boolean general) throws SQLException {
        if (ancestors.contains(ref)) throw bad("业务流程形成循环引用：" + String.join(" → ", ancestors) + " → " + ref);
        if (ancestors.size() > 12) throw bad("业务流程嵌套层数过多。");
        ObjectNode source = Workflows.current(c, Checks.uuid(ref));
        ObjectNode child = GraphOps.parse(Checks.decoded(source, "graph_json"));
        if (GeneralWorkflows.isGeneral(child) != general)
            throw GeneralWorkflows.invalid("通用工作流为 Agent 前置工作流，不能作为场景子流程引用。");

        var agent = Db.one(c, "SELECT a.id,b.workflow_id AS baseline FROM agents a "
                + "LEFT JOIN agent_graph_bases b ON b.workflow_id=a.workflow_id WHERE a.workflow_id=?", ref);
        if (agent != null) {
            if (!agent.hasNonNull("baseline")) throw bad("嵌套 Agent 缺少生成基线，请先同步其主图。");
            checkResources(c, agent.path("id").asText(), child);
        }
        validateChild(child, ancestors, agent != null);
        var trail = new LinkedHashSet<>(ancestors);
        trail.add(ref);
        expandExplicit(c, child, trail);

        int count = dest.path("nodes").size() + child.path("nodes").size() + 1;
        if (count > 128) throw bad("展开「" + source.path("name").asText() + "」后共 " + count
                + " 个节点（含返回），最多 128 个，超出 " + (count - 128) + " 个。");
        return appendChild(dest, child, source, ref, ns, x, y, inputTemplate);
    }

    private static void validateChild(ObjectNode child, Set<String> ancestors, boolean agent) {
        var hasInput = new HashSet<String>();
        var outputPorts = new HashMap<String, Set<String>>();
        for (var edge : child.path("edges")) {
            hasInput.add(edge.path("to").asText());
            outputPorts.computeIfAbsent(edge.path("from").asText(), ignored -> new HashSet<>()).add(edge.path("port").asText());
        }
        for (var node : child.path("nodes")) {
            String id = node.path("id").asText(), type = node.path("type").asText();
            String origin = node.path("config").path("origin").path("workflowId").asText();
            if (!origin.isEmpty() && ancestors.contains(origin)) throw bad("业务流程间接引用了祖先工作流：" + origin);
            // 普通工作流从当前已保存的真实版本展开，不沿用导入 JSON 自报的来源。
            if (!agent) ((ObjectNode) node.path("config")).remove("origin");
            Set<String> outputs = outputPorts.getOrDefault(id, Set.of());
            if ((!type.equals("start") && !hasInput.contains(id)) || (!type.equals("end") && outputs.isEmpty())
                    || (type.equals("branch") && !outputs.containsAll(Set.of("yes", "no"))))
                throw bad("所选业务流程中有未连接的节点或出口：" + node.path("name").asText()).node(id);
        }
    }

    /** 按命名空间平移子图。所有结束节点共用一个返回节点，供原画布的下游引用。 */
    private static String[] appendChild(ObjectNode dest, ObjectNode child, JsonNode source, String ref, String namespace,
                                        double x, double y, String inputTemplate) {
        ArrayNode nodes = (ArrayNode) dest.get("nodes"), edges = (ArrayNode) dest.get("edges");
        Map<String, String> ids = new HashMap<>();
        for (JsonNode node : child.path("nodes")) {
            String id = node.path("id").asText();
            ids.put(id, namespace + "n_" + id);
        }
        renameReferences(child, ids);
        double minX = Double.POSITIVE_INFINITY, minY = Double.POSITIVE_INFINITY;
        for (var node : child.path("nodes")) {
            minX = Math.min(minX, node.path("x").asDouble());
            minY = Math.min(minY, node.path("y").asDouble());
        }

        String entry = null, exit = namespace + "result";
        double maxX = x;
        for (JsonNode node : child.path("nodes")) {
            ObjectNode local = node.deepCopy();
            String oldId = node.path("id").asText(), id = ids.get(oldId);
            local.put("id", id).put("x", x + node.path("x").asDouble() - minX).put("y", y + node.path("y").asDouble() - minY);
            maxX = Math.max(maxX, local.path("x").asDouble());
            var fields = (ObjectNode) local.path("config");
            if (!fields.has("origin"))
                fields.set("origin", J.obj("workflowId", ref, "revision", source.get("revision"), "nodeId", oldId));
            if (fields.has("parallelGroup"))
                fields.put("parallelGroup", namespace + fields.path("parallelGroup").asText());
            if (node.path("type").asText().equals("start")) {
                entry = id;
                local.put("type", "flowInput").put("name", "进入 · " + source.path("name").asText());
                fields.put("inputTemplate", inputTemplate);
            }
            if (node.path("type").asText().equals("end")) {
                local.put("type", "flowOutput");
                edges.add(J.obj("id", namespace + "end_" + oldId, "from", id, "port", "next", "to", exit));
            }
            nodes.add(local);
        }
        for (JsonNode edge : child.path("edges")) {
            ObjectNode local = edge.deepCopy();
            for (JsonNode point : local.path("points")) {
                ((ObjectNode) point).put("x", point.path("x").asDouble() + x - minX)
                        .put("y", point.path("y").asDouble() + y - minY);
            }
            local.put("id", namespace + "e_" + edge.path("id").asText())
                    .put("from", ids.get(edge.path("from").asText())).put("to", ids.get(edge.path("to").asText()));
            edges.add(local);
        }
        nodes.add(J.obj("id", exit, "type", "flowReturn", "name", source.path("name").asText() + " · 返回",
                "x", maxX + 210, "y", y, "config", J.obj("origin",
                        J.obj("workflowId", ref, "revision", source.get("revision"), "nodeId", "return"))));
        return new String[]{entry, exit};
    }

    private static String remap(String value, Map<String, String> ids) {
        String[] pieces = value.split("\\.", 3);
        if (pieces.length != 3 || !pieces[0].equals("nodes") || !ids.containsKey(pieces[1])) return value;
        return "nodes." + ids.get(pieces[1]) + "." + pieces[2];
    }

    static void renameReferences(ObjectNode graph, Map<String, String> ids) {
        for (JsonNode edge : graph.path("edges")) {
            if (edge.path("route") instanceof ObjectNode route && route.path("field").isTextual())
                route.put("field", remap(route.get("field").asText(), ids));
        }
        for (JsonNode node : graph.path("nodes")) {
            ObjectNode fields = (ObjectNode) node.path("config");
            for (String key : List.of("template", "inputTemplate", "instruction", "query", "message", "argument", "value", "source")) {
                if (!fields.path(key).isTextual()) continue;
                Matcher matcher = PLACEHOLDER.matcher(fields.get(key).asText());
                StringBuffer out = new StringBuffer();
                while (matcher.find()) {
                    String id = matcher.group(2);
                    matcher.appendReplacement(out, Matcher.quoteReplacement(matcher.group(1) + ids.getOrDefault(id, id)));
                }
                matcher.appendTail(out);
                fields.put(key, out.toString());
            }
            if (fields.path("field").isTextual()) fields.put("field", remap(fields.path("field").asText(), ids));
            for (JsonNode binding : fields.path("bindings")) {
                if ("variable".equals(binding.path("source").asText()))
                    ((ObjectNode) binding).put("path", remap(binding.path("path").asText(), ids));
            }
        }
    }
}

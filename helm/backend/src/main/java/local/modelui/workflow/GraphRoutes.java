package local.modelui.workflow;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.persistence.Db;

/** 普通端口仍扇出。带路由的端口按规则、意图、兜底的顺序选出一条边。 */
public final class GraphRoutes {
    private static final Set<String> OPS = Set.of("eq", "ne", "gt", "gte", "lt", "lte", "contains", "exists");
    private static final int ACTUAL_TEXT_LIMIT = 192;

    private GraphRoutes() {}

    public static List<JsonNode> nextEdges(JsonNode graph, JsonNode node, String port) {
        List<JsonNode> result = new ArrayList<>();
        String source = node.path("id").asText();
        for (JsonNode edge : graph.path("edges")) {
            if (source.equals(edge.path("from").asText()) && port.equals(edge.path("port").asText())) {
                result.add(edge);
            }
        }
        if (!node.path("type").asText().equals("end") && result.isEmpty()) throw deadEnd(source, port);
        return result;
    }

    static ApiError deadEnd(String source, String port) {
        String name = switch (port) {
            case "yes" -> "「是」";
            case "no" -> "「否」";
            default -> "输出";
        };
        return new ApiError(422, "NODE_DEAD_END", name + "端口尚未连接，请接到下游节点。").node(source);
    }

    private static ApiError invalid(String message, String id) {
        return new ApiError(422, "EDGE_ROUTE_INVALID", message).edge(id);
    }

    public static ObjectNode normalize(JsonNode raw, String id) {
        String kind = raw.path("kind").asText("");
        if ("default".equals(kind)) return J.obj("kind", "default");
        if (!Set.of("rule", "intent").contains(kind)) throw invalid("请选择规则、意图或兜底。", id);

        JsonNode priority = raw.path("priority");
        if (!priority.isIntegralNumber() || !priority.canConvertToInt() || priority.asInt() < 1 || priority.asInt() > 9999)
            throw invalid("同类优先级须为 1 到 9999 的整数。", id);
        String field = raw.path("field").asText(kind.equals("intent") ? "intent" : "");
        if (field.length() > 256 || !field.matches("[\\p{L}\\p{N}_-]+(?:\\.[\\p{L}\\p{N}_-]+)*"))
            throw invalid("需要来源节点输出中的字段路径。", id);

        ObjectNode route = J.obj("kind", kind, "priority", priority, "field", field);
        if (kind.equals("intent")) {
            String intent = raw.path("intent").asText("").strip();
            if (intent.isEmpty() || intent.length() > 100) throw invalid("请填写要匹配的意图标识。", id);
            if (raw.has("description")) {
                var description = raw.get("description");
                if (!description.isTextual() || description.asText().length() > 512)
                    throw invalid("意图说明最多 512 字。", id);
                if (!description.asText().isBlank()) route.put("description", description.asText().strip());
            }
            return route.put("intent", intent);
        }

        String op = raw.path("op").asText("");
        if (!OPS.contains(op)) throw invalid("不支持该规则运算符。", id);
        if (!op.equals("exists")) {
            JsonNode value = raw.path("value");
            if (value.isMissingNode() || value.isContainerNode() || value.asText().length() > 500)
                throw invalid("规则比较值应为文本、数字、布尔值或 null。", id);
            if (Set.of("gt", "gte", "lt", "lte").contains(op) && !value.isNumber())
                throw invalid("大小比较需要数值。", id);
            if (op.equals("contains") && value.isTextual() && value.asText().isEmpty())
                throw invalid("包含规则需要非空值。", id);
            route.set("value", value);
        }
        return route.put("op", op);
    }

    static void check(JsonNode graph) {
        record Port(String source, String name) {}
        Map<Port, List<JsonNode>> byPort = new LinkedHashMap<>();
        boolean hasRoutes = false;
        for (JsonNode edge : graph.path("edges")) {
            var port = new Port(edge.path("from").asText(), edge.path("port").asText());
            byPort.computeIfAbsent(port, ignored -> new ArrayList<>()).add(edge);
            if (edge.has("route")) hasRoutes = true;
        }
        if (!hasRoutes) return;

        // 按拓扑序累积所有可能的上游，用于校验画布。实际选边时只读取本轮走过的上游。
        Map<String, Set<String>> ancestors = new HashMap<>();
        Map<String, JsonNode> nodes = new HashMap<>();
        for (JsonNode node : GraphOps.order(graph)) {
            String id = node.path("id").asText();
            nodes.put(id, node);
            Set<String> parents = new HashSet<>();
            for (JsonNode edge : graph.path("edges")) {
                if (!edge.path("to").asText().equals(id)) continue;
                String from = edge.path("from").asText();
                parents.add(from);
                parents.addAll(ancestors.getOrDefault(from, Set.of()));
            }
            ancestors.put(id, parents);
        }
        byPort.forEach((port, edges) -> checkPort(port.source(), edges, ancestors.get(port.source()), nodes));
    }

    private static void checkPort(String source, List<JsonNode> edges, Set<String> ancestors, Map<String, JsonNode> nodes) {
        if (edges.stream().noneMatch(edge -> edge.has("route"))) return;

        record Priority(String kind, int value) {}
        var priorities = new HashSet<Priority>();
        int defaults = 0;
        for (JsonNode edge : edges) {
            String id = edge.path("id").asText();
            if (!edge.has("route")) throw invalid("同一端口的普通连线请改为明确的路由或兜底边。", id);
            var route = edge.path("route");
            String kind = route.path("kind").asText();
            if (kind.equals("default")) {
                defaults++;
                continue;
            }

            String field = route.path("field").asText("");
            String qualified = field.startsWith("nodes.") ? field : "nodes." + source + "." + field;
            String[] path = qualified.split("\\.", -1);
            if (path.length < 3 || (!source.equals(path[1]) && !ancestors.contains(path[1]))
                    || !SourceValidation.defined(nodes.get(path[1]), path))
                throw invalid("路由引用了未连接的来源或已移除的字段：" + field, id);

            if (!priorities.add(new Priority(kind, route.path("priority").asInt())))
                throw invalid("同一端口同类路由的优先级不能重复。", id);
        }
        if (defaults != 1) throw invalid("路由端口需要一条且仅一条兜底边。", edges.get(0).path("id").asText());
    }

    private static int rank(JsonNode edge) {
        return switch (edge.path("route").path("kind").asText()) {
            case "rule" -> 0;
            case "intent" -> 1;
            default -> 2;
        };
    }

    public static List<JsonNode> select(Connection c, JsonNode graph, List<JsonNode> edges, JsonNode output,
                                 ObjectNode receipt) throws SQLException {
        if (edges.stream().noneMatch(edge -> edge.has("route"))) return edges;
        var ordered = new ArrayList<>(edges);
        ordered.sort(Comparator.comparingInt(GraphRoutes::rank)
                .thenComparingInt(edge -> edge.path("route").path("priority").asInt()));

        var checked = receipt.putArray("checked");
        for (JsonNode edge : ordered) {
            JsonNode route = edge.path("route");
            boolean hit = matches(route, output);
            var tested = J.obj("edgeId", edge.get("id"), "condition", route, "matched", hit);
            // 意图命中但必填入参缺失时，保留缺参证据，继续尝试后面的边。
            if (hit && "intent".equals(route.path("kind").asText())) {
                var gap = IntentInputs.missingPath(c, graph, edges, edge, output);
                if (gap != null) {
                    tested.put("matched", false).put("intentMatched", true).set("missingInput", gap);
                    receipt.set("missingInput", gap);
                    hit = false;
                }
            }
            if (route.has("field")) recordActual(tested, GraphOps.read(output, route.path("field").asText()));
            checked.add(tested);
            if (!hit) continue;

            receipt.set("selectedEdgeId", edge.get("id"));
            receipt.set("kind", route.get("kind"));
            recordUnchecked(receipt, ordered.subList(checked.size(), ordered.size()));
            return List.of(edge);
        }
        throw new ApiError(422, "EDGE_ROUTE_UNMATCHED", "输出端口没有命中路由，请检查兜底边。");
    }

    private static void recordActual(ObjectNode tested, JsonNode actual) {
        tested.put("fieldPresent", actual != null);
        if (actual == null) return;
        if (actual.isContainerNode()) {
            tested.set("actual", J.obj("type", actual.isArray() ? "array" : "object", "size", actual.size()));
        } else if (actual.isTextual() && actual.asText().length() > ACTUAL_TEXT_LIMIT) {
            tested.put("actual", actual.asText().substring(0, ACTUAL_TEXT_LIMIT) + "…");
        } else {
            tested.set("actual", actual);
        }
    }

    private static void recordUnchecked(ObjectNode receipt, List<JsonNode> remaining) {
        var unchecked = receipt.putArray("unchecked");
        for (var edge : remaining) {
            var route = edge.path("route");
            var skipped = J.obj("edgeId", edge.get("id"), "kind", route.get("kind"));
            if (route.has("priority")) skipped.set("priority", route.get("priority"));
            unchecked.add(skipped);
        }
    }

    public static JsonNode withAncestors(Connection c, String run, String source, List<JsonNode> edges,
                                  ObjectNode output) throws SQLException {
        Map<String, String> fields = new LinkedHashMap<>();
        for (var edge : edges) {
            String field = edge.path("route").path("field").asText("");
            if (!field.startsWith("nodes.")) continue;
            String[] parts = field.split("\\.", 3);
            if (parts.length == 3) fields.put(field, parts[1]);
        }
        if (fields.isEmpty()) return output;

        ObjectNode scope = J.obj();
        scope.setAll(output);
        ObjectNode named = scope.putObject("nodes");
        for (String id : new HashSet<>(fields.values())) {
            if (source.equals(id)) {
                named.set(id, output);
                continue;
            }
            var found = Db.one(c, "WITH RECURSIVE prior(id) AS ("
                    + "SELECT from_node FROM taken_edges WHERE run_id=? AND to_node=? "
                    + "UNION SELECT t.from_node FROM taken_edges t JOIN prior p ON p.id=t.to_node WHERE t.run_id=?) "
                    + "SELECT n.output_json FROM run_nodes n JOIN prior ON prior.id=n.node_id "
                    + "WHERE n.run_id=? AND n.node_id=? AND n.status='succeeded'", run, source, run, run, id);
            if (found != null) named.set(id, Checks.decoded(found, "output_json"));
        }
        return scope;
    }

    static boolean matches(JsonNode route, JsonNode data) {
        String kind = route.path("kind").asText();
        if (kind.equals("default")) return true;
        JsonNode actual = GraphOps.read(data, route.path("field").asText());
        // 缺字段与显式 JSON null 不同，后者可以参与 exists 和 eq。
        if (actual == null) return false;
        if (kind.equals("intent"))
            return actual.isTextual() && actual.asText().equals(route.path("intent").asText());

        String op = route.path("op").asText();
        JsonNode value = route.path("value");
        if (op.equals("exists")) return true;
        if (op.equals("contains")) {
            if (actual.isArray()) {
                for (JsonNode item : actual) {
                    if (item.equals(value) || item.isNumber() && value.isNumber()
                            && item.decimalValue().compareTo(value.decimalValue()) == 0) return true;
                }
                return false;
            }
            return actual.isTextual() && value.isTextual() && actual.asText().contains(value.asText());
        }

        boolean numbers = actual.isNumber() && value.isNumber();
        if (!numbers) {
            boolean equal = actual.equals(value);
            return switch (op) {
                case "eq" -> equal;
                case "ne" -> !equal;
                default -> false;
            };
        }
        int comparison = actual.decimalValue().compareTo(value.decimalValue());
        return switch (op) {
            case "eq" -> comparison == 0;
            case "ne" -> comparison != 0;
            case "gt" -> comparison > 0;
            case "gte" -> comparison >= 0;
            case "lt" -> comparison < 0;
            case "lte" -> comparison <= 0;
            default -> false;
        };
    }
}

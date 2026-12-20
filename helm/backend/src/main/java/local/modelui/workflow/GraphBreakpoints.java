package local.modelui.workflow;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.Set;
import java.util.regex.Pattern;
import local.modelui.core.ApiError;

/** 连线断点读取来源节点的输出。数组路径的索引必须采用无前导零的十进制写法。 */
final class GraphBreakpoints {
    private static final Pattern DIGITS = Pattern.compile("[0-9]+");
    private static final Pattern DECIMAL = Pattern.compile("[+-]?(?:[0-9]+(?:\\.[0-9]*)?|\\.[0-9]+)(?:[Ee][+-]?[0-9]+)?");
    private static final Set<String> RESERVED = Set.of("__proto__", "prototype", "constructor");

    private GraphBreakpoints() {}

    static ObjectNode normalize(JsonNode raw, String path, String edgeId) {
        String mode = raw.path("mode").asText("");
        if ("always".equals(mode)) return GraphOps.F.objectNode().put("mode", "always");
        if (!"condition".equals(mode) || !raw.path("field").isTextual() || !raw.path("op").isTextual()
                || (raw.has("value") && !raw.path("value").isTextual())) {
            throw failure("连线断点格式无效。", path, edgeId);
        }
        String field = raw.get("field").textValue(), op = raw.get("op").textValue();
        String value = raw.path("value").asText("");
        boolean valid = switch (op) {
            case "exists" -> value.isEmpty();
            case "eq", "ne" -> !value.isEmpty();
            case "gte", "gt", "lte", "lt" -> number(value) != null;
            default -> false;
        };
        if (!valid || !validField(field)) throw failure("连线断点条件无效。", path, edgeId);
        return GraphOps.F.objectNode().put("mode", "condition").put("field", field).put("op", op).put("value", value);
    }

    private static ApiError failure(String message, String path, String edgeId) {
        return new ApiError(422, "GRAPH_INVALID", message).at(path).edge(edgeId);
    }

    private static boolean ident(int cp) {
        return Character.isAlphabetic(cp) || cp == '_' || cp == '$';
    }

    private static boolean validField(String field) {
        for (String key : field.split("\\.", -1)) {
            if (key.isEmpty() || RESERVED.contains(key)) return false;
            if (DIGITS.matcher(key).matches()) continue;
            if (!ident(key.codePointAt(0)) || !key.codePoints().allMatch(cp -> ident(cp) || (cp >= '0' && cp <= '9'))) return false;
        }
        return true;
    }

    private static Double number(String text) {
        if (!DECIMAL.matcher(text).matches()) return null;
        try {
            double value = Double.parseDouble(text);
            return Double.isFinite(value) ? value : null;
        } catch (NumberFormatException ignored) {
            return null;
        }
    }

    static boolean matches(JsonNode rule, JsonNode data) {
        if (rule == null || rule.isNull() || rule.isMissingNode()) return false;
        if ("always".equals(rule.path("mode").asText())) return true;
        JsonNode actual = data;
        for (String key : rule.path("field").asText().split("\\.", -1)) {
            if (actual == null) return false;
            if (actual.isArray()) {
                if (!DIGITS.matcher(key).matches() || (key.length() > 1 && key.startsWith("0"))) return false;
                try { actual = actual.get(Integer.parseInt(key)); }
                catch (NumberFormatException ignored) { return false; }
            } else {
                actual = actual.get(key);
            }
        }
        if (actual == null) return false;
        String op = rule.path("op").asText(), value = rule.path("value").asText("");
        if ("exists".equals(op)) return true;
        if ("eq".equals(op) || "ne".equals(op)) {
            boolean equal;
            if (actual.isNumber()) {
                Double rhs = number(value);
                equal = rhs != null && actual.doubleValue() == rhs;
            } else if (actual.isTextual()) {
                equal = actual.textValue().equals(value);
            } else if (actual.isNull() || actual.isBoolean()) {
                equal = actual.toString().equals(value);
            } else {
                return false;
            }
            return "eq".equals(op) == equal;
        }
        Double rhs = number(value);
        if (!actual.isNumber() || rhs == null) return false;
        double left = actual.doubleValue();
        return switch (op) {
            case "gt" -> left > rhs;
            case "gte" -> left >= rhs;
            case "lt" -> left < rhs;
            case "lte" -> left <= rhs;
            default -> false;
        };
    }
}

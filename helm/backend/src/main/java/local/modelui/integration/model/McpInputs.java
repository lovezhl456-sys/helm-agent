package local.modelui.integration.model;

import com.fasterxml.jackson.databind.JsonNode;
import dev.toolcall.compat.DispatchChecks;
import dev.toolcall.compat.ToolCallStream;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import local.modelui.core.ApiError;
import local.modelui.workflow.GraphOps;

/** 在请求模型前取出本轮依据。主备模型和候选复核都不能修改来源或扩大可见工具集合。 */
final class McpInputs {
    private final Map<String,JsonNode> fields=new LinkedHashMap<>();
    private final String objectPath;
    private final JsonNode ids;
    final List<McpRegistry.Tool> tools;

    McpInputs(JsonNode policy, JsonNode context, List<McpRegistry.Tool> selected) {
        tools=authorized(policy,context,selected);
        for (var field:policy.path("match").properties()) {
            fields.put(field.getKey(),GraphOps.read(context,field.getValue().textValue()));
        }
        if (!fields.isEmpty()) {
            try { DispatchChecks.checkSources(fields); }
            catch (ToolCallStream.Failure invalid) {
                throw new ApiError(422,"MCP_SOURCE_MISSING","缺少可核对的来源值，请先取得非空的文本、数值或布尔字段。");
            }
        }
        var batch=policy.path("objects");
        objectPath=batch.path("path").textValue();
        if (objectPath==null) {
            ids=null;
        } else {
            ids=GraphOps.read(context,batch.path("source").textValue());
            try { DispatchChecks.checkObjectIds(ids); }
            catch (ToolCallStream.Failure invalid) { throw wrongObjects(); }
            if (ids.size()>8 || policy.has("batchSize") && ids.size()!=policy.path("batchSize").asInt()) throw wrongObjects();
        }
    }

    private static List<McpRegistry.Tool> authorized(JsonNode policy, JsonNode context, List<McpRegistry.Tool> selected) {
        var auth=policy.path("authorization");
        String query=policy.at("/operation/status/tool").asText("");
        if (auth.isMissingNode() && query.isEmpty()) return selected;
        Set<String> allowed=new HashSet<>();
        if (!auth.isMissingNode()) {
            var actual=GraphOps.read(context,auth.path("source").asText());
            for (var rule:auth.path("rules")) {
                if (rule.path("value").equals(actual)) {
                    for (var ref:rule.path("tools")) allowed.add(ref.asText());
                    break;
                }
            }
        }
        // 保留原别名，避免把先前 m1 的授权转移到另一个同名工具。
        var result=selected.stream().filter(tool->{
            String ref=tool.ref();
            return !ref.equals(query) && (auth.isMissingNode() || allowed.contains(ref));
        }).toList();
        if (result.isEmpty() || !auth.isMissingNode() && result.size()!=allowed.size())
            throw new ApiError(422,"MCP_AUTHORIZATION","本次输入没有匹配的工具授权，已停止请求。");
        return result;
    }

    private static ApiError wrongObjects() {
        return new ApiError(422,"MCP_OBJECTS_MISMATCH","本批须与来源中的 1 至 8 个对象一一对应，不能遗漏、重复或替换。");
    }

    void verify(List<McpRegistry.Call> calls) {
        if (!fields.isEmpty()) {
            try {
                for (var call:calls) DispatchChecks.checkArguments(call.args(),fields);
            } catch (ToolCallStream.Failure mismatch) {
                throw new ApiError(422,"MCP_SOURCE_MISMATCH","工具参数与指定的来源值不符，整批未派发。");
            }
        }
        if (ids!=null) {
            try {
                DispatchChecks.checkObjects(calls.stream().map(McpRegistry.Call::args).toList(),objectPath,ids);
            } catch (ToolCallStream.Failure mismatch) { throw wrongObjects(); }
        }
    }
}

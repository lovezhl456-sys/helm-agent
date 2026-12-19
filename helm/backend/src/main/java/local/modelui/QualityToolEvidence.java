package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.*;
import static local.modelui.QualityRecovery.digest;

/** 沿用同一侧、同一轮的模型请求与工具调用编号，不能拼接其他样本的成功回执。 */
final class QualityToolEvidence {
    private final JsonNode batch,definition;
    private final String node,server,name,target,definitionDigest;
    private final long revision;
    private final JsonNode toolPolicy;
    private final boolean description,skip,pinned;
    private final ArrayNode modelIds=J.arr(),callIds=J.arr(),examples=J.arr();
    private boolean offered,requested,matched,invoked,succeeded,simulated,covered;

    static ObjectNode binding(McpRegistry.Tool tool){
        return J.obj("serverId",tool.server().id,"revision",tool.server().revision,"toolName",tool.definition().get("name"),
            "definitionDigest",digest(tool.definition()),"alias",tool.alias());
    }

    static JsonNode definition(JsonNode pin,String name){
        for(JsonNode t:pin.path("tools"))if(name.equals(t.path("name").asText()))return t;
        return null;
    }

    static void checkSchema(JsonNode schema){
        if(!"object".equals(schema.path("type").asText()))throw QualityChangeSet.invalid();
        // 无形参的 MCP 定义可以省略 properties。其余约束使用平台已有的字段校验器，不能忽略未知约束。
        ObjectNode shape=schema.deepCopy();
        if(!shape.has("properties"))shape.putObject("properties");
        NodeFields.checkSchema(shape);
    }

    static boolean successful(JsonNode result){
        return result.path("content").isArray()&&(!result.has("isError")||result.path("isError").isBoolean()&&!result.path("isError").asBoolean());
    }

    QualityToolEvidence(JsonNode batch,JsonNode change,JsonNode release){
        this.batch=batch;
        node=change.path("nodeId").asText("");
        toolPolicy=release.path("profile").path("nodes").path(node).path("toolPolicy");
        server=change.path("resourceId").asText("");
        name=change.path("toolName").asText("");
        target=server+"/"+name;
        description="description".equals(change.path("fieldPath").asText());
        skip=description&&"skip".equals(change.path("expectedToolUse").asText());
        var pin=release.path("profile").path("mcpPinned").path(server);
        definition=definition(pin,name);
        revision=pin.path("revision").asLong();
        definitionDigest=definition==null?"":digest(definition);
        pinned=revision>0&&definition!=null&&change.path("targetRevision").asLong()==revision
            &&definitionDigest.equals(change.path("toolDefinitionDigest").asText())
            &&release.path("profile").path("mcpRevisions").path(server).asLong()==revision;
    }

    private boolean sameTool(JsonNode ref){
        return pinned&&server.equals(ref.path("serverId").asText())&&name.equals(ref.path("toolName").asText())
            &&revision==ref.path("revision").asLong()&&definitionDigest.equals(ref.path("definitionDigest").asText());
    }

    private String offeredAlias(JsonNode model){
        for(var ref:model.path("toolEvidence").path("offered")){
            if(!sameTool(ref))continue;
            for(JsonNode item:model.path("input").path("tools")){
                JsonNode tool=item.has("function")?item.path("function"):item;
                if("function".equals(item.path("type").asText())&&ref.path("alias").equals(tool.path("name"))
                    &&definition.path("inputSchema").equals(tool.path("parameters"))
                    &&(!description||definition.path("description").equals(tool.path("description"))))
                    return ref.path("alias").asText("");
            }
        }
        return "";
    }

    private boolean destination(JsonNode call){
        JsonNode ref=call.path("toolEvidence");
        if(!ref.path("invoked").asBoolean())return false;
        if("executed".equals(call.path("resultSource").asText()))return !ref.path("sandbox").asBoolean()
            &&server.equals(ref.path("actualServerId").asText())&&revision==ref.path("actualRevision").asLong();
        if("sandbox".equals(call.path("resultSource").asText())&&ref.path("sandbox").asBoolean())
            for(JsonNode config:batch.path("targets"))
                if(target.equals(config.path("resourceId").asText())&&revision==config.path("revision").asLong()
                    &&config.hasNonNull("sandboxId")&&config.path("sandboxId").equals(ref.path("actualServerId"))
                    &&config.path("sandboxRevision").asLong()>0&&config.path("sandboxRevision").asLong()==ref.path("actualRevision").asLong())return true;
        return false;
    }

    void consider(JsonNode side,JsonNode calls){
        if(!pinned)return;
        boolean selected=false,answered=false,seen=false,passed=false;
        for(JsonNode model:calls){
            if(!node.equals(model.path("nodeId").asText())||!"llm".equals(model.path("type").asText())
                ||!"executed".equals(model.path("resultSource").asText())||!"succeeded".equals(model.path("status").asText())
                ||!model.hasNonNull("callId")||model.path("round").asInt()<1)continue;
            String alias=offeredAlias(model);
            if(alias.isBlank())continue;
            seen=true;offered=true;
            modelIds.add(model.get("callId"));
            answered|=!model.path("result").path("text").asText("").isBlank();
            for(var request:model.path("result").path("message").path("tool_calls")){
                if(!alias.equals(request.path("function").path("name").asText())||!"function".equals(request.path("type").asText()))continue;
                selected=true;requested=true;
                JsonNode arguments;
                try{
                    arguments=J.parse(request.path("function").path("arguments").asText());
                    var schema=definition.path("inputSchema");
                    if(!toolPolicy.isObject())checkSchema(schema);
                    new McpToolPolicy(toolPolicy).checkReplayArguments(arguments,schema);
                }catch(ApiError invalid){continue;}
                if(request.path("id").asText("").isBlank())continue;
                matched=true;
                if(description&&!skip)passed=true;
                for(var call:calls){
                    var ref=call.path("toolEvidence");
                    if(!node.equals(call.path("nodeId").asText())||!"mcp".equals(call.path("type").asText())
                        ||!target.equals(call.path("targetId").asText())||!sameTool(ref)||!alias.equals(ref.path("alias").asText())
                        ||!model.path("round").equals(call.path("round"))||!model.path("callId").equals(ref.path("modelCallId"))
                        ||!request.path("id").equals(ref.path("requestId"))||!arguments.equals(call.path("input"))
                        ||!call.hasNonNull("callId"))continue;
                    if("simulated".equals(call.path("resultSource").asText()))simulated=true;
                    if(!destination(call))continue;
                    invoked=true;
                    if(!"succeeded".equals(call.path("status").asText())||!successful(call.path("result")))continue;
                    succeeded=true;callIds.add(call.get("callId"));
                    if(!skip)passed=true;
                }
            }
        }
        if(skip)passed=seen&&answered&&!selected&&!side.hasNonNull("error");
        if(passed){
            covered=true;
            if(side.hasNonNull("caseId"))examples.add(side.get("caseId"));
        }
    }

    ObjectNode result(){
        String reason=!pinned?"缺少可核对的候选工具定义或修订，请重新生成候选":
            !offered?"未在本轮模型请求中找到目标工具的候选定义":
            skip?(covered?"模型已查看候选说明，按预期未调用目标工具":"没有符合拒调预期的完整样本"):
            !requested?"模型未请求目标工具":!matched?"目标工具请求不符合候选入参结构":
            description?"模型已按候选说明选中目标工具":
            !invoked?(simulated?"已核验参数，仅有模拟返回，缺少工具实调":"缺少匹配服务、修订和参数的工具实调"):
            !succeeded?"目标工具没有成功回执":"目标工具的定义、参数、调用和成功回执均已核对";
        return J.obj("covered",covered,"reason",reason,"toolName",name,"targetRevision",revision,"pinned",pinned,
            "expectedToolUse",skip?"skip":"call","definitionOffered",offered,"toolRequested",requested,
            "argumentsMatched",matched,"toolInvoked",invoked,"toolSucceeded",succeeded,"simulated",simulated,
            "modelCallIds",modelIds,"callIds",callIds,"caseIds",examples,"evidenceVersion",2);
    }
}

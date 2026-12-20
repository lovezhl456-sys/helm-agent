package local.modelui.integration.model;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.net.URI;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.workflow.GraphOps;

/** GPT-6.2 的工具轮次走无状态 Responses。服务端自行保留本轮工具调用和返回的对应关系。 */
final class OpenAiResponses {
    private OpenAiResponses(){}
    static boolean enabled(ProvidersConfig.Model model,ObjectNode body){
        return model.fast() && body.has("input") && body.has("tools");
    }
    static URI endpoint(URI configured){
        String url=configured.toASCIIString();
        String suffix="/chat/completions";
        if(!url.endsWith(suffix))throw ApiError.invalid("模型服务地址不能解析成 Responses 入口。");
        return URI.create(url.substring(0,url.length()-suffix.length())+"/responses");
    }
    static ObjectNode body(ObjectNode original){
        ArrayNode tools=J.arr();
        for(var t:original.path("tools")){
            ObjectNode function=t.path("function").deepCopy();
            // 保留已接入 MCP 的可选参数，工具校验仍按节点所选的定义执行。
            tools.add(function.put("type","function").put("strict",false));
        }
        var request=J.obj("model",original.get("model"),"input",original.get("messages"),
            "store",false,"stream",false,"include",J.arr("reasoning.encrypted_content"),
            "tools",tools,"max_output_tokens",original.get("max_completion_tokens"));
        if(original.has("service_tier"))request.set("service_tier",original.get("service_tier"));
        if(original.has("reasoning_effort"))request.set("reasoning",J.obj("effort",original.get("reasoning_effort")));
        var format=original.path("response_format");
        if(format.isObject()){
            ObjectNode spec="json_schema".equals(format.path("type").asText())
                ?format.path("json_schema").deepCopy():J.obj();
            spec.set("type",format.get("type"));
            request.set("text",J.obj("format",spec));
        }
        GraphOps.recordLimit(request);
        return request;
    }
    private static ApiError malformed(){return new ApiError(422,"MODEL_RESPONSE_INVALID","模型返回的 Responses 数据不完整。");}

    /** 统一成执行器的消息格式，call_id 对应工具结果，output 中每个条目的 id 仅用于原样续传。 */
    static ObjectNode adapt(JsonNode response,ObjectNode receipt){
        for(String k:new String[]{"id","model","service_tier"}){
            String target=switch(k){case "id"->"completionId";case "model"->"returnedModel";default->"serviceTier";};
            if(response.path(k).isTextual())receipt.set(target,response.get(k));
        }
        if(!"completed".equals(response.path("status").asText())||response.hasNonNull("error")){
            String reason=response.path("incomplete_details").path("reason").asText("");
            receipt.put("finishReason","max_output_tokens".equals(reason)?"length":"incomplete");
            throw new ApiError(422,"MODEL_FINISH_REASON","max_output_tokens".equals(reason)?
                "本次推理已到输出上限，工具轮次未完整结束。":"模型没有正常完成本轮输出。");
        }
        if(!response.path("output").isArray())throw malformed();
        var calls=J.arr();var continuation=J.arr();
        var text=new StringBuilder();
        for(var item:response.path("output")){
            switch(item.path("type").asText()){
                case "reasoning" -> continuation.add(item.deepCopy());
                case "function_call" -> {
                    if(!item.path("call_id").isTextual()||!item.path("name").isTextual()||!item.path("arguments").isTextual()
                       ||(item.hasNonNull("status")&&!"completed".equals(item.path("status").asText())))throw malformed();
                    calls.add(J.obj("id",item.get("call_id"),"type","function","function",
                        J.obj("name",item.get("name"),"arguments",item.get("arguments"))));
                    continuation.add(item.deepCopy());
                }
                case "message" -> {
                    if(!"assistant".equals(item.path("role").asText())||!item.path("content").isArray())throw malformed();
                    for(var block:item.path("content")){
                        if("refusal".equals(block.path("type").asText()))
                            throw new ApiError(422,"MODEL_REFUSAL","模型拒绝了本轮请求。");
                        if(!"output_text".equals(block.path("type").asText())||!block.path("text").isTextual())throw malformed();
                        text.append(block.get("text").textValue());
                    }
                    continuation.add(item.deepCopy());
                }
                default -> throw malformed();
            }
        }
        var message=J.obj("role","assistant","content",text.toString());
        if(!calls.isEmpty()){
            message.set("tool_calls",calls);
            message.set("_responseItems",continuation);
        }
        var usage=response.path("usage");
        return J.obj("model",response.get("model"),"id",response.get("id"),"service_tier",response.get("service_tier"),
            "usage",usage.isObject()?J.obj("prompt_tokens",usage.get("input_tokens"),"completion_tokens",usage.get("output_tokens"),
                    "total_tokens",usage.get("total_tokens")):null,
            "choices",J.arr(J.obj("message",message,"finish_reason",calls.isEmpty()?"stop":"tool_calls")));
    }
}

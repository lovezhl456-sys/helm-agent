package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Map;
import java.util.concurrent.CancellationException;
import java.util.function.BooleanSupplier;

final class ProvidersModel {
    private final ProvidersHttp http;
    ProvidersModel(ProvidersHttp http){this.http=http;}
    record Request(ObjectNode body,ObjectNode rendered){}
    record Reply(ObjectNode receipt,String text,JsonNode toolMessage,ApiError error){}

    // 预检时上游变量尚无实际值，只检查模型是否支持已选选项。
    static void checkOptions(JsonNode config,ProvidersConfig.Model model){
        String effort=config.path("reasoningEffort").textValue();
        boolean fast=config.path("fastMode").asBoolean(false);
        if((effort!=null && !model.efforts().contains(effort)) || (fast && !model.fast()))
            throw new ApiError(422,"MODEL_OPTION_UNSUPPORTED","当前模型不支持所选推理强度或 Fast 模式。");
    }
    static Request prepare(JsonNode node,JsonNode context,ProvidersConfig.Model model) {
        String instruction=GraphOps.expand(GraphOps.field(node,"instruction"),context);
        String prompt=GraphOps.expand(GraphOps.field(node,"template"),context);
        String format=GraphOps.field(node,"format");
        String directive=switch(format){
            case "structured" -> "\n只输出 JSON 对象，字段必须满足以下定义：\n"+J.json(node.path("config").path("outputSchema"));
            case "list" -> "\n请输出列表，每个非空行以「- 」开头。";
            case "json" -> "\n只输出一个合法 JSON 对象，例如 {\"answer\":\"答复\"}。answer 必须为非空字符串。";
            default -> "";
        };
        ObjectNode body=body(model,instruction+directive,prompt,1024,format.equals("json") || format.equals("structured"));
        JsonNode config=node.path("config");
        if(config.has("agentRole") && context.path("conversation").isArray()){
            ArrayNode messages=(ArrayNode)body.get("messages");
            int at=1;
            for(JsonNode message:context.path("conversation")) messages.insert(at++,message.deepCopy());
        }
        if (format.equals("structured") && model.supportsNativeSchema() && NodeFields.strictCompatible(config.path("outputSchema"))) {
            body.set("response_format",J.obj("type","json_schema","json_schema",J.obj("name","workflow_result","strict",true,"schema",config.get("outputSchema"))));
        }
        String effort=config.path("reasoningEffort").textValue();
        boolean fast=config.path("fastMode").asBoolean(false);
        checkOptions(config,model);
        if(effort!=null){
            if(model.provider.equals("deepseek"))body.set("thinking",J.obj("type",effort.equals("none")?"disabled":"enabled"));
            if(!model.provider.equals("deepseek") || !effort.equals("none"))body.put("reasoning_effort",effort);
        }
        if(model.fast())body.put("service_tier",fast?"priority":"default");
        GraphOps.recordLimit(body);
        ObjectNode rendered=J.obj("instruction",instruction,"prompt",prompt,"format",format);
        if (format.equals("structured")) rendered.put("validationMode",body.path("response_format").path("type").asText().equals("json_schema")?"native_schema":"prompt_and_validate");
        return new Request(body,rendered);
    }
    static ObjectNode body(ProvidersConfig.Model m,String instruction,String prompt,int maxTokens,boolean json) {
        ArrayNode messages=J.arr(J.obj("role","system","content",instruction),J.obj("role","user","content",prompt));
        ObjectNode body=J.obj("model",m.name,"messages",messages,"stream",false);
        body.put(m.provider.equals("openai")?"max_completion_tokens":"max_tokens",maxTokens);
        if(json && m.jsonMode)body.set("response_format",J.obj("type","json_object"));
        return body;
    }
    static ObjectNode emptyReceipt() {
        return J.obj("serviceTier",null,"responseText",null,"returnedModel",null,"completionId",null,"providerRequestId",null,"finishReason",null,"usage",null,"httpStatus",null);
    }
    static ApiError unknown(){return new ApiError(422,"MODEL_OUTCOME_UNKNOWN","模型请求已派发，未能确认最终结果。不会自动重发。");}
    private static ApiError invalid(){return new ApiError(422,"MODEL_RESPONSE_INVALID","模型返回的消息为空或无法解析。");}
    private static ApiError invalidFormat(){return new ApiError(422,"MODEL_FORMAT_INVALID","提供方文本不符合节点要求的答复格式。");}
    private static JsonNode count(JsonNode v){return v.isIntegralNumber() && v.bigIntegerValue().signum()>=0 && v.bigIntegerValue().bitLength()<=64?v:null;}

    static void appendAssistant(ObjectNode body,JsonNode message,String provider) {
        if(body.has("input")){
            if(!(message.get("_responseItems") instanceof ArrayNode items)||items.isEmpty())
                throw new ApiError(422,"MODEL_RESPONSE_INVALID","缺少本轮工具调用的原始输出。");
            ((ArrayNode)body.get("input")).addAll(items);
            return;
        }
        var assistant=J.obj("role","assistant","content",message.get("content"),"tool_calls",message.get("tool_calls"));
        if("deepseek".equals(provider)&&message.path("reasoning_content").isTextual())
            assistant.set("reasoning_content",message.get("reasoning_content"));
        ((ArrayNode)body.get("messages")).add(assistant);
    }

    static void appendTool(ObjectNode body,String callId,JsonNode result){
        if(body.has("input"))((ArrayNode)body.get("input")).add(J.obj("type","function_call_output","call_id",callId,"output",J.json(result)));
        else ((ArrayNode)body.get("messages")).add(J.obj("role","tool","tool_call_id",callId,"content",J.json(result)));
    }

    Reply call(ProvidersConfig.Model model,ObjectNode body,String format,BooleanSupplier cancelled) {
        return call(model,body,format,cancelled,false,false,false);
    }

    Reply call(ProvidersConfig.Model model,ObjectNode body,String format,BooleanSupplier cancelled,
               boolean strict,boolean toolPolicy,boolean examples) {
        ObjectNode receipt=emptyReceipt();
        try {
            boolean responses=OpenAiResponses.enabled(model,body);
            var target=responses?OpenAiResponses.endpoint(model.endpoint):model.endpoint;
            RuntimePolicy.modelDestination(target,model.proxy);
            return http.request("POST",target,model.proxy,Map.of("Content-Type","application/json","Authorization","Bearer "+model.key),
                J.json(body).getBytes(StandardCharsets.UTF_8),Duration.ofSeconds(90),cancelled,(status,headers,input)->{
                    receipt.put("httpStatus",status);
                    if(model.endpoint.getHost().equals("api.openai.com"))receipt.put("providerRequestId",ProvidersHttp.header(headers,"x-request-id"));
                    if(status<200 || status>=300) {
                        ApiError err=switch(status){
                            case 401,403 -> new ApiError(422,"MODEL_AUTH","提供方拒绝认证。");
                            case 429 -> new ApiError(422,"MODEL_RATE_LIMITED","提供方限流。");
                            default -> status>=500 && status<600?unknown():new ApiError(422,"MODEL_HTTP_ERROR","提供方拒绝请求或返回重定向。");
                        };
                        throw err.upstream(status);
                    }
                    if(strict || body.has("tools")){
                        var value=ModelToolAdapter.read(input,ProvidersHttp.header(headers,"Content-Type"),
                                body,responses,receipt,strict,toolPolicy,examples);
                        return parse(responses?OpenAiResponses.adapt(value,receipt):value,format,true,receipt);
                    }
                    byte[] bytes=input.readNBytes(1024*1024+1);
                    if(bytes.length>1024*1024)throw new ApiError(422,"DATA_LIMIT","提供方响应超过 1 MiB。");
                    JsonNode value;
                    try{value=J.M.readTree(bytes);}catch(IOException malformed){throw invalid();}
                    if(value==null || !value.isObject())throw invalid();
                    return parse(value,format,false,receipt);
                });
        }catch(CancellationException aborted){throw aborted;}
        catch(ApiError error){return new Reply(receipt,null,null,error);}
        catch(IOException error){return new Reply(receipt,null,null,unknown().detail("transportFailure",J.tree(true)));}
        catch(IllegalArgumentException error){return new Reply(receipt,null,null,unknown());}
    }
    static void metadata(JsonNode value,ObjectNode receipt){
        receipt.put("returnedModel",value.path("model").textValue());
        receipt.put("completionId",value.path("id").textValue());
        receipt.put("serviceTier",value.path("service_tier").textValue());
        JsonNode c=value.path("choices").path(0);
        String reason=c.path("finish_reason").textValue();
        receipt.put("finishReason",reason);
        JsonNode u=value.path("usage");
        if(u.isObject())receipt.set("usage",J.obj("inputTokens",count(u.path("prompt_tokens")),"outputTokens",count(u.path("completion_tokens")),"totalTokens",count(u.path("total_tokens"))));
    }
    private static Reply parse(JsonNode value,String format,boolean tools,ObjectNode receipt){
        metadata(value,receipt);
        JsonNode c=value.path("choices").path(0);
        String reason=c.path("finish_reason").textValue();
        if(reason==null)throw invalid();
        JsonNode message=c.path("message");
        if("tool_calls".equals(reason) && tools && "assistant".equals(message.path("role").textValue()) && message.path("tool_calls").isArray() && !message.path("tool_calls").isEmpty())
            return new Reply(receipt,"",message,null);
        if(!reason.equals("stop"))throw new ApiError(422,"MODEL_FINISH_REASON","提供方未正常完成文本生成。");
        String role=message.path("role").textValue(),content=message.path("content").textValue();
        if(role!=null&&!role.equals("assistant") || content==null || GraphOps.trim(content).isEmpty())throw invalid();
        if(content.getBytes(StandardCharsets.UTF_8).length>GraphOps.TEXT_MAX)throw new ApiError(422,"DATA_LIMIT","模型输出超过 64 KiB。");
        receipt.put("responseText",content);
        return new Reply(receipt,formattedText(content,format),null,null);
    }

    /** 模型返回的文本与画布上指定的替代文本遵循相同的格式。 */
    static String formattedText(String content, String format) {
        if(format.equals("json")) {
            JsonNode doc;
            try{doc=J.M.readTree(content);}catch(IOException malformed){throw invalidFormat();}
            if(doc==null||!doc.path("answer").isTextual()||GraphOps.trim(doc.path("answer").textValue()).isEmpty())throw invalidFormat();
            content=J.json(doc);
        }else if(format.equals("list")) {
            for(String line:content.lines().toList()){
                String s=GraphOps.trim(line);if(s.isEmpty())continue;
                java.util.regex.Matcher match=java.util.regex.Pattern.compile("^(?:[-*•] |[0-9]+\\. )(.*)$",java.util.regex.Pattern.DOTALL).matcher(s);
                if(!match.matches() || GraphOps.trim(match.group(1)).isEmpty())throw invalidFormat();
            }
        }
        return content;
    }
}

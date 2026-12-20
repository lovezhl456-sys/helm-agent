package local.modelui.integration.model;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import dev.toolcall.compat.ToolCallStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.StandardCharsets;
import java.util.HashSet;
import java.util.List;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.workflow.GraphOps;

/** 传输由 ProvidersHttp 管理，工具定义、授权、派发和回填仍属 Helm。 */
public final class ModelToolAdapter {
    private ModelToolAdapter() {}

    public static final class Review extends ApiError {
        final transient List<ToolCallStream.Candidate> candidates;
        Review(List<ToolCallStream.Candidate> candidates) {
            super(422, "MODEL_TOOL_CANDIDATE", "模型只在正文中给出了工具调用。未执行，请核对模型与工具配置。");
            this.candidates=candidates;
            detail("candidateCount",J.tree(candidates.size()));
        }

        public void prepare(ObjectNode body, List<McpRegistry.Tool> tools, McpToolPolicy policy) {
            if(candidates.size()>8)throw new ApiError(422,"MCP_LIMIT","正文中的工具候选过多。");
            for(var candidate:candidates){
                var tool=tools.stream().filter(t -> candidate.name().equals(t.alias())).findFirst()
                        .orElseThrow(() -> new ApiError(422,"MCP_NOT_SELECTED","候选工具未被选中。"));
                policy.arguments(candidate.arguments(),tool.definition().path("inputSchema"),"候选参数不符合所选工具的输入约束。");
            }
            // 只补协议约束，不将异常正文、候选函数名或参数喂回模型，也不伪造工具结果。
            var first=body.path(body.has("input")?"input":"messages").path(0);
            if(!(first instanceof ObjectNode system) || !"system".equals(first.path("role").textValue())
                    || !first.path("content").isTextual())throw discrepancy();
            system.put("content",first.path("content").textValue()+
                    "\n如本次用户请求确实需要使用工具，请只用接口提供的原生函数调用。不要在正文中书写工具指令；不需要工具时正常回答。");
            GraphOps.recordLimit(body);
        }

        void check(ProvidersModel.Reply reply) {
            if(reply.error()!=null && !(reply.error() instanceof Review))throw reply.error();
            var message=reply.toolMessage();
            if(message==null)throw discrepancy();
            var calls=new java.util.ArrayList<ToolCallStream.Call>();
            for(var call:message.path("tool_calls")){
                var f=call.path("function");
                calls.add(new ToolCallStream.Call(call.path("id").asText(),f.path("name").asText(),f.path("arguments").asText()));
            }
            if(!ToolCallStream.matches(candidates,calls))throw discrepancy();
        }

        private static ApiError discrepancy(){
            return new ApiError(422,"MODEL_TOOL_PROTOCOL","独立复核未返回一致的原生工具调用，未派发工具。");
        }
    }

    static JsonNode read(InputStream input, String media, ObjectNode body, boolean responses,
                         ObjectNode receipt, boolean strict, boolean toolPolicy, boolean examples) throws IOException {
        var names = new HashSet<String>();
        for (var def : body.path("tools"))
            names.add((responses ? def : def.path("function")).path("name").asText());
        var protocol = responses ? ToolCallStream.Protocol.RESPONSES : ToolCallStream.Protocol.CHAT;
        // 工作流只提交整轮结果，不能将尚未终结的增量记为成功。
        var adapter = strict ? ToolCallStream.guarded(protocol, names, ignored -> {})
                             : new ToolCallStream(protocol, names, ignored -> {});
        if (strict && examples && names.isEmpty() && !toolPolicy) adapter.allowFencedExamples();
        // 仅显式启用严格模式或执行要求的节点接受分段 Chat 内容。
        if (!responses && (strict || toolPolicy)) adapter.allowChatParts();
        boolean sse = media != null && "text/event-stream".equalsIgnoreCase(media.split(";", 2)[0].strip());
        try {
            var result = sse ? adapter.readSse(input) : adapter.readJson(readBody(input));
            if (!result.notices().isEmpty()) receipt.set("toolNotices", J.tree(result.notices()));
            // 混合原生调用与候选的响应也要在候选复核、工具派发之前判断。
            if (toolPolicy && result.notices().contains(ToolCallStream.Notice.AMBIGUOUS_PARAMETER))
                throw new ApiError(422,"MODEL_TOOL_PROTOCOL","正文候选的参数边界不明确，未派发本批工具。");
            if (toolPolicy && result.notices().contains(ToolCallStream.Notice.DUPLICATE_DELTA_INDEX))
                throw new ApiError(422,"MODEL_TOOL_PROTOCOL","同一消息片段中工具调用序号重复，未派发本批工具。");
            var value=J.readTree(result.responseJson());
            if (result.kind() == ToolCallStream.Kind.REVIEW) {
                ProvidersModel.metadata(responses ? OpenAiResponses.adapt(value,receipt) : value,receipt);
                throw new Review(result.candidates());
            }
            return value;
        } catch (ToolCallStream.BlockedText blocked) {
            throw new ApiError(422, "MODEL_TOOL_BLOCKED", "检测到工具正文，已停止本次模型输出。")
                    .detail("blockReason", J.tree(blocked.reason().name()));
        } catch (ToolCallStream.Failure failure) {
            ApiError error = switch (failure.code()) {
                case BAD_ID -> new ApiError(422,"MCP_CALL_INVALID","模型返回空或重复的工具调用编号。");
                case BAD_ARGUMENTS -> new ApiError(422,"MCP_ARGUMENTS","模型工具参数必须是无重复字段的完整 JSON 对象。");
                case UNLISTED_TOOL -> new ApiError(422,"MCP_NOT_SELECTED","模型请求了当前节点未选择的工具。");
                case REFUSAL -> new ApiError(422,"MODEL_REFUSAL","模型拒绝了本轮请求。");
                case FINISH_REASON -> new ApiError(422,"MODEL_FINISH_REASON","模型未正常完成本轮输出。");
                case LIMIT -> new ApiError(422,"DATA_LIMIT","工具响应超过大小、调用数或嵌套限制。");
                default -> new ApiError(422,"MODEL_TOOL_PROTOCOL","工具响应不完整或存在冲突，本轮未派发工具。");
            };
            throw error.detail("toolProtocol", J.tree(failure.code().name()));
        } catch (CharacterCodingException invalid) {
            throw new ApiError(422,"MODEL_TOOL_PROTOCOL","模型未返回有效 UTF-8。");
        }
    }

    private static String readBody(InputStream input) throws IOException {
        byte[] raw = input.readNBytes(1024 * 1024 + 1);
        if (raw.length > 1024 * 1024) throw new ApiError(422,"DATA_LIMIT","提供方响应超过 1 MiB。");
        return StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(raw)).toString();
    }
}

package local.modelui.execution;

import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectReader;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.UUID;
import java.util.concurrent.CancellationException;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.integration.model.Providers;
import local.modelui.persistence.Db;
import local.modelui.persistence.RunState;
import local.modelui.resources.history.ResourceEvidence;
import local.modelui.workflow.GraphOps;
import local.modelui.workflow.GraphRoutes;
import local.modelui.workflow.NodeFields;

/** 模型外调和数据库提交分属两个系统，未确认的发送意图不能自动重发。 */
public final class EngineModel {
    private static final ObjectReader STRUCTURED = J.reader()
            .with(DeserializationFeature.FAIL_ON_TRAILING_TOKENS, DeserializationFeature.FAIL_ON_READING_DUP_TREE_KEY);
    private final Db db;
    private final Providers providers;

    EngineModel(Db db, Providers providers) {
        this.db = db;
        this.providers = providers;
    }

    Engine.Result call(String run, NodeExecution execution, JsonNode profile, Engine.Lease lease) {
        String key = execution.id();
        ObjectNode node = execution.node();
        GraphRoutes.nextEdges(execution.graph(), node, "next");
        Providers.Prepared request = providers.prepare(node, execution.input(), profile);
        String attempt = UUID.randomUUID().toString();
        db.tx(c -> {
            RunState.requireRunning(c, run);
            Db.exec(c, """
                    INSERT INTO model_calls(attempt_id,run_id,node_id,status,provider_label,requested_model,request_json,intent_ms)
                    VALUES(?,?,?,'dispatching',?,?,?,?)
                    """, attempt, run, key, request.provider(), request.model(), J.json(request.body()), Db.now());
            Db.event(c, run, "model.intent_recorded", key, null, J.obj("attemptId", attempt));
            return null;
        });

        barrier("intent", lease);
        ObjectNode receipt;
        String text;
        ApiError failure;
        String primaryError=null;
        Providers.Prepared actual = request;
        lease.beginExternal();
        try {
            Providers.Outcome outcome = providers.invoke(request, run, node, lease::cancelled);
            actual = outcome.actual();
            primaryError = outcome.primaryError();
            receipt = outcome.receipt();
            text = outcome.text();
            failure = outcome.error();
        } catch (CancellationException stopped) {
            throw stopped;
        } catch (ApiError error) {
            if (error.code.equals("STORE_UNAVAILABLE") || error.code.equals("STATE_CONFLICT")) throw error;
            receipt = J.obj();
            text = null;
            failure = error;
        } catch (RuntimeException unconfirmed) {
            receipt = J.obj();
            text = null;
            failure = EngineTransitions.runtime("MODEL_OUTCOME_UNKNOWN", "模型请求已开始，无法确认最终回执。");
        } finally {
            lease.endExternal();
        }
        barrier("reply", lease);
        return record(run, execution, attempt, request, actual, receipt, text, failure, primaryError, lease);
    }

    public static JsonNode structured(JsonNode schema, String text) {
        if (text == null || text.isBlank())
            throw new ApiError(422, "FIELD_VALUE_INVALID", "模型没有返回 JSON 对象。").at("$");
        JsonNode value;
        try { value = STRUCTURED.readValue(text); }
        catch (IOException malformed) {
            throw new ApiError(422, "FIELD_VALUE_INVALID", "模型答复无法解析为单个 JSON 对象。").at("$");
        }
        NodeFields.validate(schema, value, "$");
        return value;
    }

    private Engine.Result record(String run, NodeExecution execution, String attempt,
                                 Providers.Prepared request, Providers.Prepared actual, ObjectNode receipt,
                                 String text, ApiError upstreamError, String primaryError, Engine.Lease lease) {
        lease.check();
        ObjectNode context = execution.input(), node = execution.node();
        ObjectNode output = context.deepCopy();
        ApiError error = upstreamError;
        NodeFallback.Action outcome = null;
        if (error == null) {
            output.set("modelRequest", actual.rendered());
            output.put("text", text);
            try {
                if ("structured".equals(GraphOps.field(node,"format")))
                    output.set("structured", structured(node.path("config").path("outputSchema"), text));
                output.remove("nodes");
                if(node.path("config").has("agentRole") && profileHistory(context))output.remove("conversation");
                GraphOps.outputLimit(output);
                outcome = execution.checked(new GraphOps.Step(output, "next", "模型适配器已返回"));
                JsonNode diagnostic = execution.ownDiagnostic(outcome);
                if (diagnostic != null)
                    error = new ApiError(422, diagnostic.path("code").asText(), diagnostic.path("message").asText());
            } catch (ApiError invalid) {
                error = invalid;
            }
        }
        if (error != null && request.toolPolicy().isObject()) {
            receipt.putNull("responseText");
            outcome = null;
        } else if (error != null && outcome == null) outcome = execution.recover(error);
        ApiError failure = error;
        NodeFallback.Action action = outcome;
        String status = failure == null ? "succeeded" :
                failure.code.equals("MODEL_OUTCOME_UNKNOWN") ? "unknown" : "failed";
        String key = node.path("id").asText();
        Engine.Result result = db.tx(c -> {
            RunState.requireRunning(c, run);
            int changed = Db.exec(c, """
                    UPDATE model_calls SET status=?,service_tier=?,response_text=?,returned_model=?,completion_id=?,
                        provider_request_id=?,finish_reason=?,usage_json=?,http_status=?,finished_ms=?
                    WHERE attempt_id=? AND run_id=? AND status='dispatching'
                    """, status, nullableText(receipt,"serviceTier"), nullableText(receipt,"responseText"),
                    nullableText(receipt,"returnedModel"), nullableText(receipt,"completionId"),
                    nullableText(receipt,"providerRequestId"), nullableText(receipt,"finishReason"),
                    receipt.hasNonNull("usage") ? J.json(receipt.get("usage")) : null,
                    receipt.hasNonNull("httpStatus") ? receipt.get("httpStatus").asInt() : null,
                    Db.now(), attempt, run);
            if (changed != 1) throw RunState.conflict("模型回执已过期。");
            if (actual != request) {
                ResourceEvidence.record(c, "models", request.id(), request.binding().fingerprint(),
                        "工作流模型调用", false, primaryError);
            }
            ResourceEvidence.record(c,"models",actual.id(),actual.binding().fingerprint(),
                "工作流模型调用",failure==null,modelSummary(node,actual,receipt,failure));
            if (action == null) {
                EngineTransitions.fail(c, run, key, failure);
                return null;
            }
            return EngineTransitions.complete(c, run, execution, action, failure);
        });
        if (result != null) barrier("commit", lease);
        return result;
    }

    private static boolean profileHistory(JsonNode context){return context.path("conversation").isArray();}

    private static String nullableText(ObjectNode obj, String key) {
        return obj.hasNonNull(key) ? obj.path(key).asText() : null;
    }

    /** 仅隔离验收开启，测试驱动等待标记后终止进程并用同一测试库重启。 */
    private void barrier(String phase, Engine.Lease lease) {
        if (!Db.probes() || !phase.equals(System.getenv("MODEL_UI_TEST_BARRIER"))) return;
        try {
            Files.writeString(db.dir.resolve("barrier-reached"), phase, StandardCharsets.UTF_8);
        } catch (IOException e) {
            throw new ApiError(503, "STORE_UNAVAILABLE", "隔离验收停点无法写入。");
        }
        lease.awaitCancellation();
    }

    private static String modelSummary(JsonNode node,Providers.Prepared request,ObjectNode receipt,ApiError failure){
        var cfg=node.path("config");
        var body=request.body();
        String submitted=body.path("reasoning_effort").asText(body.path("reasoning").path("effort").asText(
                "disabled".equals(body.path("thinking").path("type").asText())?"关闭":"未指定"));
        String result="节点配置 · "+cfg.path("modelId").asText("默认模型")+" / 推理 "+cfg.path("reasoningEffort").asText("默认")
            +" / Fast "+(cfg.path("fastMode").asBoolean()?"开启":"关闭")
            +"；实际提交 · "+request.model()+" / 推理 "+submitted+" / 服务层级 "+body.path("service_tier").asText("未指定")
            +"；供应方回执 · "+safeFlag(receipt.path("returnedModel").asText())+" / 推理强度未证实 / 服务层级 "+safeFlag(receipt.path("serviceTier").asText());
        return failure==null?result:result+" / "+failure.code;
    }
    private static String safeFlag(String value){return value.matches("[a-zA-Z0-9_.:-]{1,140}")?value:"未证实";}
}

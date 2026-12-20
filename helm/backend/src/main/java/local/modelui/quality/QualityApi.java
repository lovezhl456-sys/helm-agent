package local.modelui.quality;

import com.fasterxml.jackson.databind.node.ObjectNode;
import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.Map;
import java.util.Objects;
import local.modelui.access.QualityEvidencePolicy;
import local.modelui.access.TeamAccess;
import local.modelui.access.TeamEvidence;
import local.modelui.access.TeamService;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.core.ServerSettings;
import local.modelui.persistence.QualityProbe;
import local.modelui.quality.release.QualityDrafts;
import local.modelui.quality.release.QualityKnowledgePublish;
import local.modelui.quality.release.QualityVersionActions;
import local.modelui.quality.release.QualityVersions;
import local.modelui.quality.retention.InspectionRetention;
import local.modelui.web.protocol.ApiSupport;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.servlet.HandlerMapping;

import static local.modelui.quality.data.QualityStore.get;
import static local.modelui.quality.data.QualityStore.require;
import static local.modelui.quality.data.QualityStore.save;

@RestController
@RequestMapping(ServerSettings.PREFIX + "/quality")
final class QualityApi {
    private static final int MAX_BODY_BYTES = 1024 * 1024;

    // 编号同时用于接口参考、接入授权和已提交的幂等回执，不能按方法顺序重新编号。
    private static final int ACCEPT_TURN = 2;
    private static final int REVIEW_INSPECTION = 14;
    private static final int QUERY_OUTCOME = 16;
    private static final int PUBLISH_KNOWLEDGE = 30;
    private static final int CREATE_EXPERIMENT = 32;
    private static final int REQUEST_APPROVAL = 35;
    private static final int DECIDE_APPROVAL = 36;
    private static final int CONFIRM_EFFECT = 37;
    private static final int STOP_EXPERIMENT = 43;

    private final Quality q;
    private final TeamService team;

    QualityApi(Quality q, TeamService team) {
        this.q = q;
        this.team = team;
    }

    @ExceptionHandler(ApiError.class)
    ResponseEntity<byte[]> rejected(ApiError error) {
        return ApiSupport.json(error.status, J.obj("error", QualityEvidencePolicy.view(error.data())));
    }

    private ResponseEntity<byte[]> dispatch(HttpServletRequest request, int op, int status) throws Exception {
        boolean read = "GET".equals(request.getMethod()) || "HEAD".equals(request.getMethod());
        String key = read ? "" : Checks.uuid(request.getHeader("Idempotency-Key"));
        byte[] raw = read ? new byte[0] : readBody(request);
        ObjectNode input = read ? query(request) : parseBody(raw);
        mergePathVariables(request, input);

        // 验签使用原始字节。调用者、操作者和流量用途只允许由服务端填充。
        String source = QualityAccess.source(request, op, input, key, raw);
        if (team.active() && "desktop".equals(source)) {
            if (TeamAccess.current() == null) throw TeamService.reauthenticate();
            if (read) q.db.read(connection -> {
                TeamAccess.checkQuality(connection, op, input);
                return null;
            });
        }
        if (!read) input.put("_key", key);
        input.put("_source", source);
        input.put("_actor", source.equals("desktop") ? TeamAccess.actor() : source);
        if (op == ACCEPT_TURN) {
            input.put("_trafficPurpose", Objects.toString(request.getAttribute("helm.trafficPurpose"), "unspecified"));
        }

        ObjectNode result;
        if (read) {
            result = QualityEvidencePolicy.safe(execute(op, input));
        } else {
            var command = new Command(op, status, source, request.getRequestURI(), key, input);
            var prepared = prepareKnowledge(command);
            result = q.db.command(connection -> write(connection, command, prepared));
            QualityProbe.pause(q.db.dir, "quality-after-commit");
        }
        if (op == ACCEPT_TURN) {
            QualityProbe.pause(q.db.dir, "quality-notify");
            q.engine.wake();
        }
        return ApiSupport.json(status, TeamAccess.masked() ? TeamEvidence.display(result) : result);
    }

    private static ObjectNode query(HttpServletRequest request) {
        ObjectNode input = J.obj();
        request.getParameterMap().forEach((key, values) -> {
            if (values.length != 1 || key.startsWith("_")) throw ApiError.invalid("查询参数无效。");
            input.put(key, values[0]);
        });
        return input;
    }

    private static byte[] readBody(HttpServletRequest request) throws IOException {
        String contentType = request.getContentType();
        if (contentType == null || !"application/json".equalsIgnoreCase(contentType.split(";", 2)[0].strip())) {
            throw new ApiError(415, "UNSUPPORTED_MEDIA_TYPE", "请提交 JSON。");
        }
        byte[] raw = request.getInputStream().readNBytes(MAX_BODY_BYTES + 1);
        if (raw.length > MAX_BODY_BYTES) throw new ApiError(413, "LIMIT_EXCEEDED", "提交内容超过 1 MiB。");
        return raw;
    }

    private static ObjectNode parseBody(byte[] raw) {
        try {
            if (!(J.readTree(raw) instanceof ObjectNode input)) throw ApiError.invalid("请提交对象。");
            for (var fields = input.fieldNames(); fields.hasNext();) {
                if (fields.next().startsWith("_")) throw ApiError.invalid("禁止指定内部字段。");
            }
            return input;
        } catch (IOException bad) {
            throw ApiError.invalid("无法读取 JSON。");
        }
    }

    private static void mergePathVariables(HttpServletRequest request, ObjectNode input) {
        Object vars = request.getAttribute(HandlerMapping.URI_TEMPLATE_VARIABLES_ATTRIBUTE);
        if (!(vars instanceof Map<?, ?> path)) return;
        path.forEach((key, value) -> {
            String name = key.toString();
            if (input.has(name) && !input.path(name).asText().equals(value.toString())) {
                throw ApiError.invalid("资源标识与路径不一致。");
            }
            input.put(name, value.toString());
        });
    }

    private record Command(int op, int status, String source, String path, String key, ObjectNode input) {
        String id(boolean member) {
            return J.hash(J.arr(member ? TeamAccess.actor() : source, path, op, key));
        }

        String digest() {
            // 接入策略可能在上游重试前变化，服务端推导的用途不属于上游原始报文。
            return J.hash(op == ACCEPT_TURN ? input.deepCopy().without("_trafficPurpose") : input);
        }
    }

    private QualityKnowledgePublish.Prepared prepareKnowledge(Command command) throws Exception {
        if (command.op() != PUBLISH_KNOWLEDGE) return null;
        // 编码在写事务外完成。写入时再次检查权限，防止准备期间发生撤权。
        boolean member = team.active() && "desktop".equals(command.source());
        return q.recovery.knowledge.prepare(command.input(), command.id(member), member);
    }

    private ObjectNode write(Connection connection, Command command,
                             QualityKnowledgePublish.Prepared prepared) throws Exception {
        int op = command.op();
        ObjectNode input = command.input();
        if (op == CONFIRM_EFFECT) {
            var experiment = require(connection, "experiments", input.path("experimentId").asText());
            QualityAccess.verifyAgent(command.source(), experiment.path("agentId").asText());
        }
        boolean member = command.source().equals("desktop") && team.active();
        if (member) TeamAccess.checkQuality(connection, op, input);

        // 先验权再查回执。相同命令只能读取同一内容的结果，不能再次执行。
        String id = command.id(member);
        String digest = command.digest();
        var existing = get(connection, "commands", id);
        if (existing != null) {
            if (!digest.equals(existing.path("digest").asText())) {
                throw new ApiError(409, "IDEMPOTENCY_CONFLICT", "相同幂等键已用于其他内容。");
            }
            if (op == REVIEW_INSPECTION) return InspectionRetention.reviewReceipt(existing.path("response"));
            return (ObjectNode) existing.path("response");
        }

        boolean repeatedDecision = member && op == DECIDE_APPROVAL
                && !"pending".equals(require(connection, "approvals", input.path("approvalId").asText()).path("status").asText());
        var result = QualityEvidencePolicy.safe(op == PUBLISH_KNOWLEDGE
                ? q.recovery.knowledge.publish(connection, input, prepared)
                : execute(op, input));
        String agentId = input.path("agentId").asText(result.path("agentId").asText("local"));
        if (member) audit(connection, command, result, repeatedDecision);
        save(connection, "commands", J.obj(
                "id", id, "agentId", agentId, "source", command.source(), "op", op, "digest", digest,
                "response", result, "status", "completed", "actor", input.path("_actor")));
        QualityProbe.pause(q.db.dir, "quality-before-commit");
        return result;
    }

    private static void audit(Connection connection, Command command, ObjectNode result,
                              boolean repeatedDecision) throws SQLException {
        int op = command.op();
        String object = switch (op) {
            case REQUEST_APPROVAL, DECIDE_APPROVAL -> result.path("approvalId").asText(command.path());
            case CREATE_EXPERIMENT, STOP_EXPERIMENT -> result.path("experimentId").asText(command.path());
            default -> command.path();
        };
        String action = TeamAccess.qualityAction(op);
        if (op == STOP_EXPERIMENT && "cancelled".equals(result.path("status").asText())) action = "withdraw";
        if (op == DECIDE_APPROVAL && "reject".equals(command.input().path("decision").asText())) action = "reject";
        String note = switch (op) {
            case REVIEW_INSPECTION -> "巡检复核";
            case QUERY_OUTCOME -> "请求业务补查";
            default -> command.input().path("reason").asText("已受理");
        };
        if (repeatedDecision) {
            action = "receipt";
            note = "已有相同决定，返回原回执";
        }
        TeamService.log(connection, TeamAccess.actor(), action, object, note, command.status());
    }

    private ObjectNode execute(int op, ObjectNode input) throws Exception {
        if (op <= 5) return q.traffic.handle(op, input);
        if (op >= 18 && op <= 31) return q.recovery.handle(op, input);
        return switch (op) {
            case 45 -> q.db.tx(c -> QualityDrafts.build(c, q.runtime, input));
            case 46 -> q.db.read(c -> QualityVersions.read(c, q.runtime, input));
            case 47 -> q.db.read(c -> QualityVersionActions.preview(c, q.runtime, input));
            case 48 -> q.db.tx(c -> QualityVersionActions.restore(c, q.runtime, input));
            default -> q.operations.handle(op, input);
        };
    }

    @PostMapping("/agents/{agentId}/releases")
    ResponseEntity<byte[]> registerRelease(HttpServletRequest request) throws Exception {
        return dispatch(request, 1, 201);
    }

    @PostMapping("/agents/{agentId}/draft-candidates")
    ResponseEntity<byte[]> draftCandidate(HttpServletRequest request) throws Exception {
        return dispatch(request, 45, 201);
    }

    @GetMapping("/agents/{agentId}/versions")
    ResponseEntity<byte[]> versions(HttpServletRequest request) throws Exception {
        return dispatch(request, 46, 200);
    }

    @GetMapping("/agents/{agentId}/draft-preview")
    ResponseEntity<byte[]> previewDraft(HttpServletRequest request) throws Exception {
        return dispatch(request, 47, 200);
    }

    @PostMapping("/agents/{agentId}/versions/{releaseId}/restore-candidates")
    ResponseEntity<byte[]> restoreCandidate(HttpServletRequest request) throws Exception {
        return dispatch(request, 48, 201);
    }

    @PostMapping("/agents/{agentId}/sessions/{sessionId}/turns")
    ResponseEntity<byte[]> acceptTurn(HttpServletRequest request) throws Exception {
        return dispatch(request, 2, 202);
    }

    @GetMapping("/requests")
    ResponseEntity<byte[]> requests(HttpServletRequest request) throws Exception {
        return dispatch(request, 3, 200);
    }

    @GetMapping("/requests/{runId}")
    ResponseEntity<byte[]> request(HttpServletRequest request) throws Exception {
        return dispatch(request, 4, 200);
    }

    @GetMapping("/agents/{agentId}/releases")
    ResponseEntity<byte[]> releases(HttpServletRequest request) throws Exception {
        return dispatch(request, 5, 200);
    }

    @PostMapping("/agents/{agentId}/sessions/{sessionKey}/end")
    ResponseEntity<byte[]> closeSession(HttpServletRequest request) throws Exception {
        return dispatch(request, 6, 202);
    }

    @GetMapping("/agents/{agentId}/policy")
    ResponseEntity<byte[]> policy(HttpServletRequest request) throws Exception {
        return dispatch(request, 7, 200);
    }

    @PutMapping("/agents/{agentId}/policy")
    ResponseEntity<byte[]> updatePolicy(HttpServletRequest request) throws Exception {
        return dispatch(request, 8, 200);
    }

    @PostMapping("/agents/{agentId}/standards/drafts")
    ResponseEntity<byte[]> draftStandard(HttpServletRequest request) throws Exception {
        return dispatch(request, 9, 202);
    }

    @PutMapping("/agents/{agentId}/standards/drafts/{draftId}")
    ResponseEntity<byte[]> editStandard(HttpServletRequest request) throws Exception {
        return dispatch(request, 10, 200);
    }

    @PostMapping("/agents/{agentId}/standards/drafts/{draftId}/decisions")
    ResponseEntity<byte[]> decideStandard(HttpServletRequest request) throws Exception {
        return dispatch(request, 11, 200);
    }

    @GetMapping("/inspections")
    ResponseEntity<byte[]> inspections(HttpServletRequest request) throws Exception {
        return dispatch(request, 12, 200);
    }

    @GetMapping("/inspections/{inspectionId}")
    ResponseEntity<byte[]> inspection(HttpServletRequest request) throws Exception {
        return dispatch(request, 13, 200);
    }

    @PostMapping("/inspections/{inspectionId}/reviews")
    ResponseEntity<byte[]> review(HttpServletRequest request) throws Exception {
        return dispatch(request, 14, 200);
    }

    @PostMapping("/agents/{agentId}/outcome-events")
    ResponseEntity<byte[]> outcome(HttpServletRequest request) throws Exception {
        return dispatch(request, 15, 202);
    }

    @PostMapping("/outcomes/{outcomeId}/queries")
    ResponseEntity<byte[]> queryOutcome(HttpServletRequest request) throws Exception {
        return dispatch(request, 16, 202);
    }

    @GetMapping("/outcomes")
    ResponseEntity<byte[]> outcomes(HttpServletRequest request) throws Exception {
        return dispatch(request, 17, 200);
    }

    @PostMapping("/agents/{agentId}/repairs")
    ResponseEntity<byte[]> createRepair(HttpServletRequest request) throws Exception {
        return dispatch(request, 18, 202);
    }

    @GetMapping("/repairs")
    ResponseEntity<byte[]> repairs(HttpServletRequest request) throws Exception {
        return dispatch(request, 19, 200);
    }

    @GetMapping("/repairs/{repairId}")
    ResponseEntity<byte[]> repair(HttpServletRequest request) throws Exception {
        return dispatch(request, 20, 200);
    }

    @PostMapping("/repairs/{repairId}/decisions")
    ResponseEntity<byte[]> decideRepair(HttpServletRequest request) throws Exception {
        return dispatch(request, 21, 200);
    }

    @PostMapping("/repairs/{repairId}/retries")
    ResponseEntity<byte[]> retryRepair(HttpServletRequest request) throws Exception {
        return dispatch(request, 22, 202);
    }

    @GetMapping("/candidates/{candidateId}")
    ResponseEntity<byte[]> candidate(HttpServletRequest request) throws Exception {
        return dispatch(request, 23, 200);
    }

    @PostMapping("/agents/{agentId}/replays")
    ResponseEntity<byte[]> createReplay(HttpServletRequest request) throws Exception {
        return dispatch(request, 24, 202);
    }

    @GetMapping("/replays")
    ResponseEntity<byte[]> replays(HttpServletRequest request) throws Exception {
        return dispatch(request, 25, 200);
    }

    @GetMapping("/replays/{batchId}")
    ResponseEntity<byte[]> replay(HttpServletRequest request) throws Exception {
        return dispatch(request, 26, 200);
    }

    @GetMapping("/replays/{batchId}/cases/{caseId}")
    ResponseEntity<byte[]> replayCase(HttpServletRequest request) throws Exception {
        return dispatch(request, 27, 200);
    }

    @PostMapping("/replays/{batchId}/cancel")
    ResponseEntity<byte[]> cancelReplay(HttpServletRequest request) throws Exception {
        return dispatch(request, 28, 200);
    }

    @GetMapping("/knowledge-changes/{knowledgeChangeId}/impact")
    ResponseEntity<byte[]> impact(HttpServletRequest request) throws Exception {
        return dispatch(request, 29, 200);
    }

    @PostMapping("/knowledge-changes/{knowledgeChangeId}/publish")
    ResponseEntity<byte[]> publishKnowledge(HttpServletRequest request) throws Exception {
        return dispatch(request, 30, 200);
    }

    @GetMapping("/gates/{gateId}")
    ResponseEntity<byte[]> gate(HttpServletRequest request) throws Exception {
        return dispatch(request, 31, 200);
    }

    @PostMapping("/agents/{agentId}/experiments")
    ResponseEntity<byte[]> experiment(HttpServletRequest request) throws Exception {
        return dispatch(request, 32, 201);
    }

    @GetMapping("/experiments")
    ResponseEntity<byte[]> experiments(HttpServletRequest request) throws Exception {
        return dispatch(request, 33, 200);
    }

    @GetMapping("/experiments/{experimentId}")
    ResponseEntity<byte[]> getExperiment(HttpServletRequest request) throws Exception {
        return dispatch(request, 34, 200);
    }

    @PostMapping("/experiments/{experimentId}/stop")
    ResponseEntity<byte[]> stopExperiment(HttpServletRequest request) throws Exception {
        return dispatch(request, 43, 200);
    }

    @PostMapping("/experiments/{experimentId}/stages")
    ResponseEntity<byte[]> appendStages(HttpServletRequest request) throws Exception {
        return dispatch(request, 44, 201);
    }

    @PostMapping("/experiments/{experimentId}/approvals")
    ResponseEntity<byte[]> requestApproval(HttpServletRequest request) throws Exception {
        return dispatch(request, 35, 201);
    }

    @PostMapping("/approvals/{approvalId}/decisions")
    ResponseEntity<byte[]> decideApproval(HttpServletRequest request) throws Exception {
        return dispatch(request, 36, 200);
    }

    @PostMapping("/experiments/{experimentId}/effects")
    ResponseEntity<byte[]> confirmEffect(HttpServletRequest request) throws Exception {
        return dispatch(request, 37, 200);
    }

    @GetMapping("/approvals")
    ResponseEntity<byte[]> approvals(HttpServletRequest request) throws Exception {
        return dispatch(request, 39, 200);
    }

    @GetMapping("/experiments/{experimentId}/stages/{stageId}/metrics")
    ResponseEntity<byte[]> metrics(HttpServletRequest request) throws Exception {
        return dispatch(request, 40, 200);
    }

    @GetMapping("/experiments/{experimentId}/stages/{stageId}/recommendation")
    ResponseEntity<byte[]> recommendation(HttpServletRequest request) throws Exception {
        return dispatch(request, 41, 200);
    }

    @PostMapping("/agents/{agentId}/stage-checks")
    ResponseEntity<byte[]> checkStages(HttpServletRequest request) throws Exception {
        return dispatch(request, 42, 200);
    }

}

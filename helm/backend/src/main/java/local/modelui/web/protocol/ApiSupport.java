package local.modelui.web.protocol;

import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.core.Reply;
import local.modelui.core.ServerSettings;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;

/** 管理端 JSON 的统一读取、字段权限和响应格式。 */
public final class ApiSupport {
    private static final int MAX_BODY_BYTES = 1024 * 1024;

    private ApiSupport() {}

    public static JsonNode body(HttpServletRequest request) throws IOException {
        String type = request.getContentType();
        if (type == null || !type.split(";", 2)[0].strip().equalsIgnoreCase("application/json")) {
            throw new ApiError(415, "UNSUPPORTED_MEDIA_TYPE", "需要 application/json。");
        }

        // 分块传输可能没有 Content-Length，实际读取时仍要限制字节数。
        if (request.getContentLengthLong() > MAX_BODY_BYTES) throw bodyTooLarge();
        byte[] raw = request.getInputStream().readNBytes(MAX_BODY_BYTES + 1);
        if (raw.length > MAX_BODY_BYTES) throw bodyTooLarge();

        String route = request.getRequestURI().substring(ServerSettings.PREFIX.length());
        try {
            // 仅模型设置拒绝重复键，防止同一供应商的配置被后续字段静默覆盖。
            JsonNode data = route.equals("/model-settings")
                    ? J.reader().with(DeserializationFeature.FAIL_ON_READING_DUP_TREE_KEY).readValue(raw)
                    : J.readTree(raw);
            if (data == null || data.isMissingNode()) throw new IOException();
            TeamAccess.validateBody(route, data);
            return data;
        } catch (IOException e) {
            throw ApiError.invalid("请求须为有效 JSON。");
        }
    }

    private static ApiError bodyTooLarge() {
        return new ApiError(413, "LIMIT_EXCEEDED", "请求体超过限制。");
    }

    public static ResponseEntity<byte[]> json(int status, JsonNode value) {
        return ResponseEntity.status(status).contentType(MediaType.APPLICATION_JSON)
                .body(J.json(value).getBytes(StandardCharsets.UTF_8));
    }

    public static ResponseEntity<byte[]> ok(JsonNode value) {
        return json(200, value);
    }

    public static ResponseEntity<byte[]> reply(Reply result) {
        return json(result.status(), result.data());
    }
}

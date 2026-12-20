package local.modelui.core;

import com.fasterxml.jackson.databind.node.ObjectNode;

public class ApiError extends RuntimeException {
    public final int status;
    public final String code;
    private final ObjectNode details;
    public ApiError(int status, String code, String message) {
        super(message); this.status=status; this.code=code; details=J.obj("code",code,"message",message);
    }
    public static ApiError invalid(String message) { return new ApiError(400,"INVALID_REQUEST",message); }
    public ApiError node(String id) { details.put("nodeId",id); return this; }
    public ApiError edge(String id) { details.put("edgeId",id); return this; }
    public ApiError at(String path) { details.put("path",path); return this; }
    public ApiError upstream(int value) { details.put("upstreamStatus",value); return this; }
    public ApiError detail(String key,com.fasterxml.jackson.databind.JsonNode value) { details.set(key,value.deepCopy()); return this; }
    public ObjectNode data() { return details.deepCopy(); }
}

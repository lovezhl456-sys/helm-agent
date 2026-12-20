package local.modelui.execution.trace;

import com.fasterxml.jackson.databind.JsonNode;
import java.util.Objects;
import local.modelui.core.ApiError;

/**
 * 一次节点执行期间的调用记录。每个并行分支单独进入作用域，复用工作线程时不能继承上一轮证据。
 * 资源适配器只记录派发和回执，记录的存储方式由发起方提供。
 */
public final class CallTrace implements AutoCloseable {
    @FunctionalInterface
    public interface Recorder {
        Attempt begin(String type, String target, JsonNode input, int round);
    }

    public interface Attempt extends AutoCloseable {
        void link(String externalId);
        void finish(JsonNode result, ApiError error);
        @Override void close();
    }

    private static final ThreadLocal<CallTrace> CURRENT = new ThreadLocal<>();
    private static final Attempt UNTRACKED = new Attempt() {
        @Override public void link(String externalId) {}
        @Override public void finish(JsonNode result, ApiError error) {}
        @Override public void close() {}
    };

    private final CallTrace parent;
    private final Recorder recorder;
    private boolean closed;

    private CallTrace(Recorder recorder) {
        parent = CURRENT.get();
        this.recorder = recorder;
        CURRENT.set(this);
    }

    public static CallTrace open(Recorder recorder) {
        return new CallTrace(Objects.requireNonNull(recorder));
    }

    // 在已有作用域中运行不记入线上证据的节点时，暂时屏蔽外层记录器。
    public static CallTrace untracked() {
        return new CallTrace(null);
    }

    public static boolean online() {
        var scope = CURRENT.get();
        return scope != null && scope.recorder != null;
    }

    public static Attempt begin(String type, String target, JsonNode input, int round) {
        var scope = CURRENT.get();
        if (scope == null || scope.recorder == null) return UNTRACKED;
        return scope.recorder.begin(type, target, input, round);
    }

    @Override
    public void close() {
        if (closed) return;
        if (CURRENT.get() != this) throw new IllegalStateException("调用记录须由当前线程按作用域逆序关闭。");
        if (parent == null) CURRENT.remove();
        else CURRENT.set(parent);
        closed = true;
    }
}

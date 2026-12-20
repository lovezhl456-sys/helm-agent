package local.modelui.core;

/** 历史归档、旧库交接和消息防重使用同一保留期限。 */
public final class HistoryPolicy {
    public static final long WINDOW_MS = 7L * 86_400_000L;

    private HistoryPolicy() {}
}

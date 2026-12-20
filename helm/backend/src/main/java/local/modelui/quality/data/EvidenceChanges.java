package local.modelui.quality.data;

import com.fasterxml.jackson.databind.JsonNode;
import java.util.HashSet;
import java.util.Set;

import static local.modelui.quality.data.QualityData.text;

/**
 * 标记登记之后被写过的请求。标记随写事务产生，回滚最多导致下次多读一次原记录。
 * 这里只保留编号，不持有快照、连接或业务回调。窗口失效后必须完整读库。
 */
public final class EvidenceChanges implements AutoCloseable {
    private static final Set<EvidenceChanges> active = new HashSet<>();
    private final String agent;
    private final int limit;
    private final Set<String> requests = new HashSet<>();

    private EvidenceChanges(String agent, int limit) {
        this.agent = agent;
        this.limit = limit;
    }

    public static synchronized EvidenceChanges watch(String agent, int limit) {
        var marker = new EvidenceChanges(agent, limit);
        active.add(marker);
        return marker;
    }

    public static synchronized void changed(String table, JsonNode value) {
        if (active.isEmpty()) return;
        String run = switch (table) {
            case "requests", "exposures", "inspection_turns" -> text(value, "id");
            case "outcomes" -> text(value, "parentId");
            case "findings" -> text(value, "runId");
            default -> "";
        };
        if (run.isEmpty()) return;
        String agent = text(value, "agentId");
        active.removeIf(marker -> {
            if (!marker.agent.equals(agent)) return false;
            marker.requests.add(run);
            if (marker.requests.size() <= marker.limit) return false;
            marker.requests.clear();
            return true;
        });
    }

    public boolean active() {
        synchronized (EvidenceChanges.class) {
            return active.contains(this);
        }
    }

    public boolean needsRefresh(int threshold) {
        synchronized (EvidenceChanges.class) {
            return !active.contains(this) || requests.size() >= threshold;
        }
    }

    /** 空集合代表没有变化，null 代表记录不再完整，不能使用基线。 */
    public Set<String> snapshot() {
        synchronized (EvidenceChanges.class) {
            return active.contains(this) ? Set.copyOf(requests) : null;
        }
    }

    @Override
    public void close() {
        synchronized (EvidenceChanges.class) {
            active.remove(this);
            requests.clear();
        }
    }
}

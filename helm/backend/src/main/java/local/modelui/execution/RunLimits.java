package local.modelui.execution;

import java.util.Map;

/** 单进程容量。保留原单类 34 条的上界，默认给另一类另留两个位置。 */
public record RunLimits(int total, int lane, int active, int suspended, int onlineSuspended, int agentSuspended, long waitTimeoutMs,
                 int onlineWorkers, int debugWorkers, int onlineBranches, int debugBranches,
                 int reviewWorkers, int replayWorkers) {
    static RunLimits load(Map<String,String> env) {
        int lane=setting(env,"LANE_LIMIT",34,1,34);
        int total=setting(env,"TOTAL_LIMIT",lane+Math.min(2,lane),lane,2*lane);
        int suspended=setting(env,"SUSPENDED_LIMIT",lane,0,lane);
        // 默认保留在线普通请求名额，并让第二个 Agent 也能创建待办。小容量时至少可接一笔审批。
        int online=setting(env,"ONLINE_SUSPENDED_LIMIT",Math.min(suspended,Math.max(1,lane-2)),0,suspended);
        int agent=setting(env,"AGENT_SUSPENDED_LIMIT",Math.min(online,Math.max(1,online-2)),0,online);
        return new RunLimits(total,lane,setting(env,"ACTIVE_LIMIT",lane,1,lane),
                suspended,online,agent,
                setting(env,"WAIT_TIMEOUT_MS",86_400_000,1_000,1_814_400_000),
                setting(env,"ONLINE_WORKERS",2,1,8),setting(env,"DEBUG_WORKERS",2,1,8),
                setting(env,"ONLINE_BRANCHES",2,1,16),setting(env,"DEBUG_BRANCHES",2,1,16),
                setting(env,"REVIEW_WORKERS",1,0,4),setting(env,"REPLAY_WORKERS",1,0,4));
    }

    private static int setting(Map<String,String> env,String name,int fallback,int min,int max) {
        String key="MODEL_UI_RUN_"+name;
        String text=env.get(key);
        if(text==null||text.isBlank())return fallback;
        try {
            int value=Integer.parseInt(text.strip());
            if(value>=min&&value<=max)return value;
        } catch(NumberFormatException ignored) {
            // 启动时统一报出配置名与范围，避免无意放宽上限。
        }
        throw new IllegalArgumentException(key+" 必须是 "+min+" 到 "+max+" 之间的整数。");
    }
}

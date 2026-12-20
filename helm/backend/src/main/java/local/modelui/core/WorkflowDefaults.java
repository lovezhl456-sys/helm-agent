package local.modelui.core;

/** 公共图标识用于兼容已有库和目录查询，迁移时保持不变。 */
public final class WorkflowDefaults {
    public static final String AGENT_TEMPLATE = "ae000008-0000-4000-8000-000000000001";
    public static final String REWRITE = "ae000011-0000-4000-8000-000000000001";
    public static final String JOIN = "agent_general_join";

    /** 已批准操作的回执由执行器管理，不允许图输入或业务接口传入。 */
    public static final String APPROVED_ACTIONS = "_approvedActions";

    private WorkflowDefaults() {}
}

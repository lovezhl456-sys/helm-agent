# Helm Agent 项目说明书

[仓库首页](../README.md) · [用户手册](docs/user-guide.md) · [部署手册](docs/deployment/README.md) · [模块架构](docs/architecture.md) · [代码导读](docs/code-map.md) · [开发与验收](docs/verification.md)

## 1. 目标与角色

Helm 把客服流程设计、请求复盘、版本验证和分流审批放到一个工作台。客服运营人员维护可回答的范围和处理流程，开发人员接入接口与工具，质检人员根据执行证据定位问题，发布负责人决定哪个版本可以承接流量。

例如，知识库可以说明退款通常需要几天。判断某位顾客是否已经收到退款，还需要对应的业务记录。若只拿到支付状态，流程可以转人工复核，或要求补充退款申请信息。团队可以在业务图、提示词和评测标准中分别规定执行动作、回复方式和通过条件。

| 角色 | 先完成的任务 | 交接给下一位的证据 |
| --- | --- | --- |
| 业务编排者 | 用两条输入验证普通工作流，再绑定到 Agent | 输入、预期分支、流程修订和请求 ID |
| 接入开发者 | 明确哪些调用会写入外部系统，配置凭据、出站授权和错误分支 | 测试环境回执、返回字段和失败处理 |
| 质检人员 | 固定样本与评测标准，对照原始请求和候选回答 | 首个出错节点、改动范围、逐项评分与缺失证据 |
| 发布负责人 | 审核准入与本档流量计划，确认版本实际生效 | 审批记录、分组、实际曝光和风险处置记录 |

## 2. 一条消息如何经过系统

普通工作流可以直接在画布上执行，无需先创建 Agent。下图描述 [Agent 公共模板](backend/src/nodes/agent-template.json)生成的主图。入口同时做知识召回和意图识别。业务流程由连线决定，最后的模型节点综合本轮证据生成会话答复。

~~~mermaid
flowchart LR
    A[用户问题] --> B[知识召回]
    A --> C[意图识别]
    B --> D{汇合与选边}
    C --> D
    D -->|配置了规则且命中| E[执行选中的业务流程]
    D -->|意图命中且必填项齐全| E
    D -->|兜底| F[生成会话答复]
    E -->|业务输出| F
    F --> H[返回答复]
~~~

请求受理时保存执行快照。即使中途暂停或失败，也可以在请求日志里复盘已经经过的步骤。

- **Agent 配置**保存人设、开场白和选中的资源。生成主图时，[模板生成器](backend/src/main/java/local/modelui/agent/AgentTemplate.java)把业务流程展开到独立的 Agent 工作流。修改公共模板后，明确同步再核对主图。
- **画布连线**负责判断条件。同一输出端口先判断规则，再判断意图，同类按优先级数字从小到大匹配。意图匹配但必填项缺失时，记录缺项并继续判断。最后走唯一的兜底边。编辑时分别试运行命中规则、仅命中意图和两者都未命中的样例。
- **资源节点**可以检索知识、执行固定版本的 Python 函数、请求 HTTP API，或由模型选择已授权的 MCP 工具。需要人工确认的动作会暂停，审批后再按保存的执行上下文继续。
- **执行日志**按请求组织。先锁定请求和修订，再沿实际路径定位节点。历史回放读取当时记录，重跑或回归会产生新的执行行为。

## 3. 管理对象和变更影响

| 对象 | 如何组织 | 修改后需要检查 |
| --- | --- | --- |
| Agent | 分类树、绑定资源、调试会话、生成的主工作流 | 当前草稿、已登记的版本和实际流量归属 |
| 工作流 | 分类、Agent 工作流或普通工作流、业务用途 | 连线条件、输入引用、修订以及已引用此图的 Agent |
| 知识库 | 场景和库标签用于管理选库，FAQ 和表格切片可设置内容标签 | 绑定库、有效条目和内容标签限定召回。共享内容变更要核对所有受影响引用方 |
| Python 函数 | 分类、版本、入参与出参 | 画布固定引用版本，发布新版本后由编排者选择升级 |
| HTTP API | 接口定义、参数映射、返回值和调试 | 区分读写，检查凭据范围、失败分支和调用回执 |
| MCP 工具 | 服务、发现的工具与授权范围 | 检查选择的工具名、参数和结果，只按需开放写权限 |

### 修改后，什么会立即变化？

- **来源流程更新**后，在各个 Agent 的「来源版本」中独立选择升级，检查主图差异。模型提示词或主图保存后，先在调试会话验证，再通过版本流程变更线上行为。
- **共享知识**按库维护。库场景帮助管理和选库，在线召回取决于已绑定的库、内容有效性和内容标签。走质量发布流程更新共享知识时，应回归所有受影响的引用方。恢复某个 Agent 的版本不会撤销共享知识改动。
- **运行环境**也会改变结果。版本图相同，模型、代理、工具授权或出站目标发生变化时，仍应从请求记录核对实际调用。

## 4. 从问题到候选版本

1. 从请求日志或巡检结果定位问题。核对用户原意、当轮执行图、工具返回和最终业务结果。接口成功和业务办结需要分别验证。
2. 为每个 Agent 维护人工审核后的评测标准，明确评测项、分母与准入条件。区分历史巡检所用标准和回归目标标准。
3. 根据 Agent 的修复模式选择人工确认方案或自动创建修复与回归任务。保留归因证据、变更范围和失败原因。
4. 选取历史案例，明确实验变量。选中的调用重新执行。其他调用先核对案例、执行路径、调用对象、轮次与输入摘要。只有符合复用条件时才能使用历史结果。写操作依赖隔离环境或模拟结果，核对每一项评分的证据来源。
5. 查看未通过项和缺失证据，再决定是否提交流量申请。申请、批准和实际曝光分别核对。分流可按用户标识哈希或可信上游分组进行。缺标识的会话留在稳定版。每次扩量需要审批，风险处置取决于配置和证据。

调试会话、历史回归和线上流量有各自的入口。排查时可按[代码导读](docs/code-map.md)定位调用，再用[质量接口参考](backend/specs/009-agent-quality-loop/contracts/api.md)核对具体参数。核心实现见[回放匹配](backend/src/main/java/local/modelui/quality/replay/QualityReplayMatcher.java)、[候选准入](backend/src/main/java/local/modelui/quality/release/QualityGates.java)、[流量分配](backend/src/main/java/local/modelui/quality/traffic/QualityRouting.java)和[风险处理](backend/src/main/java/local/modelui/quality/traffic/QualityRisk.java)。

## 5. 工程结构与运行边界

~~~mermaid
flowchart TB
    UI[桌面浏览器] --> N[Nginx 网关]
    N -->|静态页面| W[前端静态服务]
    N -->|同源 API| S[Spring Boot]
    S --> DB[(MySQL 8.4)]
    M[一次性迁移任务] --> DB
    S --> K[本地知识编码器]
    S --> P[受限 Python 函数进程]
    S -->|按出站授权| X[模型和外部工具]
~~~

[业务模块](docs/architecture.md)在同一份 Java 服务包中运行，前端继续从原有页面地址进入。默认 Compose 有四个常驻服务，分别是网关、静态前端、后端和 MySQL。Java 服务通过网关提供 API，知识编码器和 Python 执行进程随后端运行。使用外置 MySQL 时不启动本地数据库容器。自动化还会使用独立的临时 SQLite 库。

| 维护任务 | 源码入口 |
| --- | --- |
| 修改页面或公共控件 | [页面模块](frontend/features/) · [共享组件](frontend/shared/) · [入口引用检查](deploy/check-layout.py) |
| 查看应用初始化和访问边界 | [启动与装配](backend/src/main/java/local/modelui/Application.java) · [服务配置](backend/src/main/java/local/modelui/core/ServerSettings.java) · [团队访问](backend/src/main/java/local/modelui/access/TeamBoundary.java) |
| 排查 Agent 调试提交 | [消息受理](backend/src/main/java/local/modelui/agent/Agents.java) · [会话与资源绑定](backend/src/main/java/local/modelui/agent/AgentRunBindings.java) · [请求入队](backend/src/main/java/local/modelui/execution/Runs.java) |
| 修改默认编排或运行逻辑 | [公共模板](backend/src/nodes/agent-template.json) · [执行引擎](backend/src/main/java/local/modelui/execution/Engine.java) · [状态流转](backend/src/main/java/local/modelui/execution/EngineTransitions.java) |
| 排查历史请求、排队或等待 | [日志](backend/src/main/java/local/modelui/logs/Logs.java) · [容量](backend/src/main/java/local/modelui/execution/RunCapacity.java) · [等待](backend/src/main/java/local/modelui/execution/RunWaiting.java) |
| 接入模型、函数和知识 | [模型样例](backend/deploy/model.example.json) · [函数](backend/src/main/java/local/modelui/integration/function/FunctionsRuntime.java) · [混合检索](backend/src/main/java/local/modelui/knowledge/KnowledgeSearch.java) |
| 检查持久化 | [MySQL 表与增量脚本](backend/specs/012-helm-platform-migration/tables/) · [SQLite 迁移](backend/migrations/) |
| 验证外部事件格式 | [事件约定](backend/specs/009-agent-quality-loop/contracts/api.md) · [合成契约检查](backend/tests/suites/quality/quality_partner_contract.py) |

## 6. 采用前的验证清单

- 用内置案例验证命中、未命中、人工拒绝和重试，确认重试没有产生重复业务效果。
- 在目标环境验证角色权限、数据库恢复、队列容量、连接超时和知识召回质量。
- 只用经过授权和脱敏的样本评价在线模型。核对费用、调用范围和对外发送的字段。
- 外部平台契约样例只检查数据结构。接入真实客服渠道、业务结果回传、组织身份与操作审批时，仍需在对应环境完成联调。
- 公开仓提供了本机部署路径。对外提供服务前请按[安全说明](../SECURITY.md)审查身份、网络和数据保留策略。

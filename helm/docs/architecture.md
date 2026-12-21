# Helm 架构与目录

[项目说明书](../README.md) · [按请求读代码](code-map.md) · [开发与验收](verification.md) · [仓库规范](../../AGENTS.md)

Helm 保持单仓开发，桌面页面和 Spring Boot 服务分目录维护。Java 按业务和依赖边界分包，服务仍统一构建为一个 JAR。MySQL 与 Nginx 的部署方式见[部署手册](deployment/README.md)。

## 怎么找代码

| 要修改的功能 | 页面资源 | Java 入口 |
| --- | --- | --- |
| 人设、资源绑定、会话 | [Agent](../frontend/features/agents/) | [Agent 配置与会话](../backend/src/main/java/local/modelui/agent/) |
| 工作流定义、节点与连线 | [画布](../frontend/features/canvas/) | [图定义与校验](../backend/src/main/java/local/modelui/workflow/) |
| 运行、暂停和恢复 | [共享画布](../frontend/shared/canvas/) | [执行引擎](../backend/src/main/java/local/modelui/execution/) |
| 请求检索与回放 | [日志](../frontend/features/logs/) | [请求日志](../backend/src/main/java/local/modelui/logs/) |
| 知识检索 | [知识库](../frontend/features/knowledge/) | [表格、FAQ 和混合检索](../backend/src/main/java/local/modelui/knowledge/) |
| 模型、MCP、HTTP API、Python 函数 | [业务页面](../frontend/features/) | [接入适配](../backend/src/main/java/local/modelui/integration/) |
| 巡检、候选、回归和发布 | [质量工作台](../frontend/features/quality/) | [质量模块](../backend/src/main/java/local/modelui/quality/) |

仓库根目录保留入口说明和安全说明。`helm/deploy` 管理镜像、配置、启动、交接和验收入口。`helm/backend/deploy` 管理服务端构建、原生运行时和 CI 作业。请勿在工作区内放置线上配置、业务数据或凭据。

## 业务代码放在哪里

- [应用装配](../backend/src/main/java/local/modelui/Application.java) 负责启动与绑定依赖。基础值对象、输入检查、JSON 和环境配置位于 [core](../backend/src/main/java/local/modelui/core/)。[持久化](../backend/src/main/java/local/modelui/persistence/) 负责 SQL、数据库切换和事务。
- [RunBindings](../backend/src/main/java/local/modelui/execution/RunBindings.java) 规定一次运行提交需要的会话操作。[AgentRunBindings](../backend/src/main/java/local/modelui/agent/AgentRunBindings.java) 在同一事务中核对消息编号、资源、会话和草稿修订。画布执行同样检查绑定资源。
- [Db](../backend/src/main/java/local/modelui/persistence/Db.java) 的写权限检查和运行事件监听由入口显式装配。事件和关联的业务记录在同一事务提交，任何一方失败都回滚。提交完成后才唤醒事件订阅者。
- 质量模块按 [数据与校验](../backend/src/main/java/local/modelui/quality/data/)、[巡检](../backend/src/main/java/local/modelui/quality/inspection/)、[候选修复](../backend/src/main/java/local/modelui/quality/repair/)、[回归执行](../backend/src/main/java/local/modelui/quality/replay/)、[版本和准入](../backend/src/main/java/local/modelui/quality/release/) 及[流量与风险](../backend/src/main/java/local/modelui/quality/traffic/)分别组织。找某个 API 时，从[接口编号表](../backend/specs/009-agent-quality-loop/contracts/api.md)找到控制器操作，再沿传入的请求 ID、版本或批次定位。

## 跨模块改动怎么判断归属

下面的箭头表示源码依赖。运行时由应用入口把实现注入消费者。图中只列出最容易误写的方向。

```mermaid
flowchart LR
    Agent[Agent 主图生成] --> Graph[工作流图与校验]
    Agent --> Execute[运行提交与执行]
    Execute --> Graph
    Execute --> Hook[运行跟踪与保留策略接口]
    Quality[质量与发布] --> Hook
    Graph --> Definitions[召回选项和接口修订]
    Quality --> Evidence[质量记录与策略快照]
    Tools[模型与工具] --> DB[持久化与运行状态]
    Evidence --> DB
    DB --> Core[公共值与错误]
```

| 需求 | 代码位置与边界 |
| --- | --- |
| 允许一种新的路由 | 在 [GraphRoutes](../backend/src/main/java/local/modelui/workflow/GraphRoutes.java) 校验连线和选择下游。运行、预检和回放使用相同的端口与断路判断 |
| 变更 Agent 的公共前置流程 | [AgentPreprocessors](../backend/src/main/java/local/modelui/agent/AgentPreprocessors.java) 生成 Agent 的前置图。[Workflows](../backend/src/main/java/local/modelui/workflow/Workflows.java) 负责写图和修订。普通工作流无需构造 Agent 服务 |
| 变更工具调用和回执处理 | 在[模型适配层](../backend/src/main/java/local/modelui/integration/model/)处理授权、业务占用和协议。需要确认运行仍在执行时，在原事务调用 [RunState](../backend/src/main/java/local/modelui/persistence/RunState.java)。下游答复和结束节点由执行层的 [ReceiptLock](../backend/src/main/java/local/modelui/execution/ReceiptLock.java) 校验 |
| 变更巡检或发布策略 | [PolicySnapshots](../backend/src/main/java/local/modelui/quality/data/PolicySnapshots.java) 负责按时间或明确版本读取。[RepairIntake](../backend/src/main/java/local/modelui/quality/data/RepairIntake.java) 核对授权范围内的归属与证据并去重。修复模块通过 [RepairReplay](../backend/src/main/java/local/modelui/quality/repair/RepairReplay.java) 申请回归 |
| 变更记录留存 | [执行接口](../backend/src/main/java/local/modelui/execution/trace/)约定何时检查停流、写调用记录和清理到期数据。质检实现按[归档策略](../backend/src/main/java/local/modelui/quality/retention/)和原始事务处理，执行器不导入具体质检类 |

## 前端资源如何解析

每个 HTML 入口都留在 [frontend](../frontend/) 的根目录，原有 URL 和书签可以继续使用。页面装配所需的脚本与样式，保持执行顺序。脚本里通过 DOM 写入的链接和 `fetch` 的相对地址通常从当前页面解析，动态 `import()` 从发起导入的脚本解析，样式中的 `url()` 从 CSS 所在目录解析。三者随文件迁移的改法不同。独立嵌入组件 [model-ui.js](../frontend/shared/model/model-ui.js) 保留为单独入口。前端镜像在根目录创建同一文件的硬链接，保留旧网关的加载方式。新网关优先读取当前路径，仅在组件返回 404 时回退到旧镜像的根路径。通过 [Nginx 网关](../deploy/gateway.conf) 访问原地址 `/practice/model-ui/model-ui.js` 和新路径会收到同一份脚本。

共享画布只负责绘制和交互基础行为。控件由编辑页负责装配，日志页复用画布时保持只读。工具执行规则的[独立编辑器](../frontend/features/tool-rules/)随画布按顺序加载。页面专用的选择器留在页面目录，共享 API 模块只处理请求和结果。

## 测试放在哪里

- [suites](../backend/tests/suites/) 放业务验证和断言。质量案例采用业务名称，通过聚合入口保留既有 US 编号。
- [support](../backend/tests/support/) 放可复用的环境、数据和辅助操作。其他用例需要同一套准备逻辑时，在这里复用。
- [browser](../backend/tests/browser/) 放无头桌面操作和浏览器断言，[fixtures](../backend/tests/fixtures/) 放合成数据。实际操作应覆盖成功、失败、重试与重新打开。
- [部署测试](../deploy/tests/) 负责首装、文档、资源引用和模块约束。修改目录时从仓库根运行 `python3 -B -m unittest discover -s helm/deploy/tests`。业务用例的逻辑编号、平台限制和构建前提见[开发与验收](verification.md)。

## 自动检查能发现什么

[源码与服务包检查](../backend/deploy/module_boundaries.py)读取包声明、业务导入和 JDK 的 `jdeps` 输出。源码检查能覆盖编译时内联的常量，服务包检查能覆盖全限定名引用、迁移漏打包和旧类残留。公开的顶层类型应当有其他包的实际引用。Spring Boot 启动器调用的 `Application` 是唯一例外。引入包循环时会输出完整环路。反射、配置字符串与脚本运行时装配需要继续用启动和业务用例验证。

[结构测试](../deploy/tests/test_module_boundaries.py)在单目录达到 20 个直接业务源码时要求复核。先找职责混杂或变更频率不同的部分，独立出有具体调用者的模块。不要按文件序号切块。公开 HTML、第三方源码和生成物分别由[页面与构建检查](../deploy/check-layout.py)、[工具快照校验](../deploy/toolcall-source.py)和[画布渲染器同步脚本](../backend/deploy/sync_wire_renderers.py)维护。

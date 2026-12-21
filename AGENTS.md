# Helm 开发规范

适用于整个仓库。先读 [架构与目录](helm/docs/architecture.md)，按要解决的业务问题找到模块和验收入口。

## 给 DeepSeek Flash 等编程助手的入口

Helm 是客服 Agent 和工作流的桌面工作台。仓库根下的 `helm/` 包含原生 JavaScript 前端、Java 21 / Spring Boot 服务和交付脚本。命令均在仓库根执行。接手时先分清用户在操作工作台、排查某次请求，还是要改代码。选下面一行，沿调用链补读所需文件即可。

| 要解决的问题 | 从哪里查 | 如何判断 |
| --- | --- | --- |
| 第一次使用 | [隔离环境首装](helm/docs/deployment/README.md) → [退款核验示例](helm/docs/user-guide.md) | 用模板「退款申请核验」创建副本。选「后端执行」，A1024 在复核后走 6 个节点，Z9999 跳过复核走 5 个节点。合成订单无需模型密钥 |
| 画布试运行与日志不同 | [画布 runBackend](helm/frontend/features/canvas/app.js) → [Api.submit](helm/backend/src/main/java/local/modelui/web/Api.java) → [请求回放](helm/frontend/features/logs/request-replay.js) | 先确认用的是后端执行。用请求 ID 对照提交时的图与修订，本地模拟不会生成后端请求 |
| Agent 保存后主图变了 | [编辑器](helm/frontend/features/agents/agents.js) → [Agents.save](helm/backend/src/main/java/local/modelui/agent/Agents.java) → [AgentTemplate.generate](helm/backend/src/main/java/local/modelui/agent/AgentTemplate.java) | 区分首次创建、普通保存与显式同步。配置页绑定资源，路由规则在画布连线上编辑 |
| 选错了业务流程 | [GraphRoutes.select](helm/backend/src/main/java/local/modelui/workflow/GraphRoutes.java) → [路由边界用例](helm/backend/tests/suites/workflows/routing_boundaries.py) | 普通出口可扇出。路由出口先规则、再意图、最后兜底，同类优先级数字小的先试。意图匹配仍缺入参时看 `missingInput` |
| 知识召回与表格导入 | [Knowledge](helm/backend/src/main/java/local/modelui/knowledge/Knowledge.java) · [KnowledgeTables](helm/backend/src/main/java/local/modelui/knowledge/KnowledgeTables.java) · [导入用例](helm/backend/tests/suites/knowledge/knowledge_sheet_import.py) | 场景用于找库。召回看绑定库和内容标签。首张表含公式应返回 422，旧数据与修订保持不变 |
| 线上回答和回归不一致 | [请求导读](helm/docs/code-map.md) → [调用匹配](helm/backend/src/main/java/local/modelui/quality/replay/QualityReplayMatcher.java) | 用 `runId` 查当次图、修订和节点回执。先看实验变量、历史身份、次序与成功状态，再判断复用。日志回放不会重发业务请求 |
| 部署切换或回退 | [switch.py](helm/deploy/switch.py) → [隔离测试](helm/deploy/tests/test_switch.py) | 主口与额外入口各自核对静态文件和受保护实验。验证脚本优先用测试替身，不直接执行切换 |

用 Python 3.12 在本地列出与改动有关的验收项。以下两条只列任务，不执行测试。

~~~sh
python3 -B helm/deploy/verify.py list --job implementation
python3 -B helm/deploy/verify.py list --job quality
~~~

开发前先找一个应成功和一个应拒绝的输入。用下方检查核对结构，再按[验收手册](helm/docs/verification.md)选业务套件。汇报时区分源码推断、实际跑过的命令与依赖受限的部分。只贴脱敏的节点证据，避免上传会话、录音、凭据或完整私有配置。

> 示例任务　订单同时满足人工复核规则和退款查询意图。请沿主图生成、出口选边和请求日志解释实际路径，指出缺少必填参数时应检查的证据。先只读排查。

## 模块与依赖

- 同一个业务能力的实现、专用资源和用例放在对应功能目录。只有确有多个使用方、职责清楚的代码才放入共享目录。避免用 `utils`、`common` 或编号文件堆积无关实现。
- 新增文件先检查目标目录。接近 20 个直接源码文件时复核职责。持续增加同名前缀、跨业务混放、修改一个功能须同时搜索多个无关目录，都应触发拆分。按职责命名，避免机械分卷和空壳转发。
- Java 包名对应源文件目录。核心值类型和持久化代码不能反向调用 Agent 或质检实现。跨模块只公开必要的类型、方法和不可变结果，禁止为通过编译批量公开成员。业务包使用显式导入，避免通配符掩盖依赖。业务扩展优先通过明确的参数、接口和装配入口接入。
- 前端保留原 HTML 地址。页面专用资源放在 `features/<业务>/`，共用资源放在 `shared/<职责>/`。保持相对路径、脚本执行顺序、动态加载和缓存更新规则。共享代码不能反向导入页面专用实现。修改共享文件前先找全引用方。
- 测试用例按业务和场景命名。可复用的数据构造、登录、回执和部署替身放在测试支持层。共享模块不能反向依赖具体用例，不得为迁移引入搜索路径补丁、旧名转发层或整份复制。
- 固定来源的工具兼容快照与画布渲染器遵循现有导入流程。保留锁文件、来源和许可证，不直接分叉生成物。

## 变更与验证

1. 保留工作区已有修改。涉及包迁移时同步更新 Java 导入、静态和动态资源引用、Docker 构建白名单、部署脚本、CI 入口及文档链接。不得扩大镜像输入到运行目录。
2. 用清楚的名称表达业务意图。错误、重试、恢复、权限与事务边界优先写清控制流，中文注释说明原因和必须保留的行为。一次重构避免夹带策略变更。
3. 先按[开发与验收](helm/docs/verification.md)跑受影响用例，再按影响面扩展。测试入口迁移需核对用例编号、测试收集数量与实际执行。对失败、拒绝和中断恢复保留反例，禁止通过删除断言或跳过用例换取通过。
4. 从仓库根运行下列检查。严格布局检查要求新增文件已加入 Git 索引。

~~~sh
python3 -B helm/backend/deploy/module_boundaries.py
python3 -B -m unittest discover -s helm/deploy/tests
python3 -B helm/deploy/check-layout.py --require-tracked
python3 -B .github/scripts/check_public.py
~~~

新增目录达到 20 个直接源码时，先复核职责并修正目录划分。确需例外，在[结构测试](helm/deploy/tests/test_module_boundaries.py)中限定目录，写清原因和复核条件。计数只覆盖业务 Java、前端脚本和样式、自有测试代码。HTML 公开入口、生成物及外部锁定快照按各自清单检查。

修改 Java 后，用 JDK 21 对新构建的服务包执行 `python3 -B helm/backend/deploy/module_boundaries.py --jar helm/backend/target/model-ui-service.jar`。该命令已放入 [check.sh](helm/backend/deploy/check.sh)。

桌面验收覆盖笔记本和大屏、鼠标和键盘、浅色和深色主题。业务回归采用独立临时库和可控替身，正式流量、真实模型及部署操作需要各自明确授权。详见[安全说明](SECURITY.md)。

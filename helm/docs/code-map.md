# 跟着一次客服请求读代码

[项目说明书](../README.md) · [操作手册](user-guide.md) · [测试命令](verification.md) · [质量接口参考](../backend/specs/009-agent-quality-loop/contracts/api.md)

从一条回答「订单已支付」的记录开始。用户问的可能是「退款到账了吗」。排查时先确认入口和实际执行版本，再查业务返回、模型输入与最终答复。不要用今天的画布解释昨天的请求。

## 先辨认请求来自哪里

表中路径都以 `/api/model-ui/v1` 为前缀。用 **runId** 串联同一次执行。会话可以有多轮，每轮请求单独保存。

| 入口 | 起点 | 执行依据 | 首先核对 |
| --- | --- | --- | --- |
| 画布后端试运行 | [app.js](../frontend/app.js) 的 `runBackend` → [Api.submit](../backend/src/main/java/local/modelui/Api.java) | `POST /runs` 提交的图与输入。绑定工作流时还要核对修订 | 请求 ID、工作流 ID、修订、当时的执行图 |
| Agent 会话调试 | [agents.js](../frontend/agents.js) → [AgentApi](../backend/src/main/java/local/modelui/AgentApi.java) → [Agents.send](../backend/src/main/java/local/modelui/Agents.java) | 已保存的主图、当前会话与本轮消息 | 会话、Agent 修订、主图修订、来源流程 |
| 上游业务会话 | [QualityApi.acceptTurn](../backend/src/main/java/local/modelui/QualityApi.java) 的 Q02 | 受信请求、已登记版本、分流记录 | Q03 按请求查找，Q04 对照实际版本、路径和曝光 |
| 回归对照 | [QualityApi.createReplay](../backend/src/main/java/local/modelui/QualityApi.java) 的 Q24 | 冻结样本、对照两侧、实验变量和目标标准 | 批次、案例、原请求 ID、每次调用的结果来源 |

**画布本地回放与日志播放都不会重新调用业务接口。** 调试新请求与发起回归可能执行新调用，排查外部副作用前先分清入口。

## 1. 保存 Agent 和运行 Agent 是两件事

1. [Agents.save](../backend/src/main/java/local/modelui/Agents.java) 读取配置和来源版本，区分预览、普通保存与显式同步公共模板。预览时先看差异。需要保留的主图编辑不能只改公共模板。
2. [AgentTemplate.generate](../backend/src/main/java/local/modelui/AgentTemplate.java) 从[公共模板](../backend/src/nodes/agent-template.json)出发。读 `bindResources` 看库与工具，读 `expandBindings` 看如何替换业务流程占位，读 `appendChild` 和 `remap` 看子图节点与变量引用的重命名。
3. 运行时用 [GraphRoutes.select](../backend/src/main/java/local/modelui/GraphRoutes.java) 解释哪条边生效。普通端口会扇出。配置了路由的端口按规则、意图、兜底选一条，同类数字小的先判断。检查 `selectedEdgeId` 与 `checked`。若 `intentMatched=true` 但有 `missingInput`，模型可能已经分对意图，问题出在参数缺失。

回归入口有[画布选边](../backend/tests/agent_canvas_routes.py)、[来源版本](../backend/tests/agent_sources.py)和[编辑恢复](../backend/tests/agent_editor_recovery.py)。改人设后要同时检查旧草稿和新会话。

## 2. 请求重试、事件重连和执行恢复

| 现象 | 看哪里 | 判断方法 |
| --- | --- | --- |
| 点击运行后丢了响应 | [Runs.parseSubmission、priorReply、enqueue](../backend/src/main/java/local/modelui/Runs.java) | 同一提交键和相同请求返回原运行，修改请求后复用键会冲突。请求摘要、已保存原图摘要、展开后执行图摘要各有用途 |
| 页面断线又恢复 | [Api.events、resumePosition、stream](../backend/src/main/java/local/modelui/Api.java) 与 [app.js](../frontend/app.js) 的 `observe` | 核对事件序号和当前快照。重新订阅事件无须再提交运行 |
| 等待复核或断点 | [EngineTransitions](../backend/src/main/java/local/modelui/EngineTransitions.java) 的 `decide`、`release`、`recover` | 确认原运行的等待位置、处理决定和恢复状态。界面显示等待时不要另建一笔写请求 |
| 有请求却找不到某节点 | [RequestIndex.query](../backend/src/main/java/local/modelui/RequestIndex.java) 和 [Logs.trace](../backend/src/main/java/local/modelui/Logs.java) | 先用 `GET /request-logs` 找请求，再用 `GET /request-logs/{id}` 查节点。清除 `q`、`nodeType`、`state` 后核对整条路径 |

实例状态保存在 `runs`，节点状态在 `run_nodes`，顺序事件在 `run_events`。只按时间排序可能混淆同时启动的分支。结合事件序号和命中的连线还原先后关系。修改检索时回归[请求索引](../backend/tests/request_index.py)、[搜索权限](../backend/tests/request_search_privacy.py)和[日志返回位置](../backend/tests/phase1_trace.py)。

## 3. 模型和工具分别查证

- **模型从哪里读**。看 [ProvidersConfig](../backend/src/main/java/local/modelui/ProvidersConfig.java) 和 [ModelSettings](../backend/src/main/java/local/modelui/ModelSettings.java)。先核对只读挂载、网页写入的私有副本和环境变量优先级，再看节点引用的模型。配置可读与服务商成功应答需要分别验证。
- **模型发出了什么**。看 [ModelToolAdapter](../backend/src/main/java/local/modelui/ModelToolAdapter.java)。正文里出现类似工具调用的文字只代表候选。启用复核时还要对照后续结构化调用。底层 [ToolCallStream](../backend/src/main/java/dev/toolcall/compat/ToolCallStream.java) 由固定源码快照提供，[升级方法](verification.md#工具调用兼容与模型配置)包含摘要校验。
- **业务侧执行了什么**。看 [McpExecution](../backend/src/main/java/local/modelui/McpExecution.java) 的 `calls` 与 `invoke`。先验证整批工具和参数，再逐项派发。用调用 ID 对照实际请求和回执，尤其要检查模型候选未被接受时的派发次数。

### 工具执行规则分别在哪里生效

1. [规则编辑器](../frontend/tool-rules/editor.js)负责画布交互。[ToolPolicyConfig](../backend/src/main/java/local/modelui/ToolPolicyConfig.java)验证配置、路径和工具绑定。运行与回放使用各自冻结的配置。
2. [McpInputs](../backend/src/main/java/local/modelui/McpInputs.java)读取本轮来源并缩小可见工具范围。主备模型和复核沿用同一份结果。通用的参数来源和逐项核对逻辑在 [DispatchChecks](../backend/src/main/java/dev/toolcall/compat/DispatchChecks.java)，组件不访问服务、数据库或模型。
3. [McpExecution.checkTurn](../backend/src/main/java/local/modelui/McpExecution.java)供真实执行和质量回放共用。真实执行由 [McpOperations](../backend/src/main/java/local/modelui/McpOperations.java) 占用业务键、标记派发并按配置核实未知结果。[McpOperationStore](../backend/src/main/java/local/modelui/McpOperationStore.java)通过事务复用 `quality_commands` 表，独占 `mcp:v1:` 前缀。该记录独立于原运行的保留期限。回放只检查业务键，不占用生产记录。
4. [ReceiptLock](../backend/src/main/java/local/modelui/ReceiptLock.java)从已完成的步骤和本轮配置恢复可信值。检查所走路径、答复步骤和最终输出，避免结束模板或后续答复改写。相关实现保持在 Helm 后端包内，编辑器与独立组件都不直接依赖持久化类。

改动后用[模型设置测试](../backend/tests/model_settings.py)核对配置来源，用[协议回归](../backend/tests/tool_call_compat.py)核对分片、错误和取消。[派发回归](../backend/tests/tool_execution.py)统一发现并执行 `tests/tool_dispatch` 下的三个套件。可复用的模型、出票、查证和数据库操作放在该包内的 `*_fixture.py`，通用运行与质量夹具在 `runtime_support.py` 和 `quality_support.py`。新增派发用例直接引用夹具，避免从其他用例导入。测试输入只用合成数据。

## 4. 修复后，为什么有的调用没有再执行？

[QualityChangeSet.apply](../backend/src/main/java/local/modelui/QualityChangeSet.java) 按提案顺序应用改动。上一项可能已经替换子流程或升级工具，定位下一项目标时要看已更新的图。最后统一核对固定工具定义、受影响路径和图的有效性。

[QualityReplayMatcher.call](../backend/src/main/java/local/modelui/QualityReplayMatcher.java) 每次只处理一个案例的一侧。按下列顺序排查。

1. **先查本侧已提交的回执**。任务中断后，`resume` 核对调用位置、节点、对象、轮次和输入摘要。已记录的失败交给失败分支，不能因恢复进程再次派发。
2. **再看是否强制执行**。`selected` 表示该节点是本次实验变量。即使输入不变，首次走到这里也要重新求值。
3. **再找原请求里对应的调用**。核对 Agent、原请求、实例路径、节点、类型、目标、轮次、采用的尝试和出现次序。同一轮两次调用同名工具，要按顺序对应各自的 `historicalCallId`。
4. **最后看证据与输入**。可复用的成功记录还要通过历史入参校验。当前输入 MD5 一致时才是 `matched`。输入改变为 `changed`，没有有效历史为 `missing`。需要重跑时按调用策略执行，写操作检查隔离或模拟回执。逐项核对 `resultSource`，不能把模拟成功计为真实业务办结。

针对重复调用，见[同轮工具回归](../backend/tests/quality_responses_replay.py)。改匹配逻辑时，应同时验证未选变量的复用、选中变量的重跑和中断后的恢复。

## 5. 分了组，为什么看不到曝光？

[QualityRouting.route](../backend/src/main/java/local/modelui/QualityRouting.java) 先核对流量用途和资格，再查当前实验里的会话记录。新会话按用户 ID 哈希或受信上游分组。已存在的分组随会话保留。缺标识或分组无效时，`excluded` 与 A 组都走稳定版，但统计口径不同。

按[接口表](../backend/specs/009-agent-quality-loop/contracts/api.md)检查 Q35 申请、Q36 决策和适用时的 Q37 生效回执。Q04 返回的 `assignment` 记录分配，`exposure` 记录实际执行。对照 `assignedReleaseId` 和 `releaseId`，再查是否仅为晋升后的风险监测。Q38 是内部回滚，人工停流使用 Q43。

[实验回归](../backend/tests/quality_us7.py)覆盖缺标识、后补标识、过期上游分组和停流。改动前后应对相同用户、同一会话、同一轮请求分别比较分组、版本与曝光数。

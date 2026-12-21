# Helm Agent · 源码地图

**从一条请求开始。** 画布保存、Agent 保存和会话发送是三个不同入口。诊断先取发生问题的那一轮 `runId`，历史请求要看当时的快照。

- 从会话过来，沿 [AgentApi](../../backend/src/main/java/local/modelui/agent/AgentApi.java) 找 `Agents.send`，再对照主图、来源流程和本轮会话。公共模板在[模板文件](../../backend/src/nodes/agent-template.json)，已有 Agent 的同步是显式操作。
- 从后台运行过来，用 [Runs](../../backend/src/main/java/local/modelui/execution/Runs.java) 对照请求状态和节点回执。从修复任务过来，先查 [QualityRepairs](../../backend/src/main/java/local/modelui/quality/repair/QualityRepairs.java) 的处理模式。
- 资源选择影响排查范围。库场景用于管理和选库，实际召回看绑定库、有效内容和内容标签。先检查 [KnowledgeSearch](../../backend/src/main/java/local/modelui/knowledge/KnowledgeSearch.java) 所见输入，再判断是否要改模型提示词。

## 从问题定位文件

| 要解决的问题 | 从哪里查 | 如何判断 |
| --- | --- | --- |
| 第一次使用 | [隔离环境首装](../deployment/README.md) → [退款核验示例](../user-guide.md) | 用模板「退款申请核验」创建副本。选「后端执行」，A1024 在复核后走 6 个节点，Z9999 跳过复核走 5 个节点。合成订单无需模型密钥 |
| 画布试运行与日志不同 | [画布 runBackend](../../frontend/features/canvas/app.js) → [Api.submit](../../backend/src/main/java/local/modelui/web/Api.java) → [请求回放](../../frontend/features/logs/request-replay.js) | 先确认用的是后端执行。用请求 ID 对照提交时的图与修订，本地模拟不会生成后端请求 |
| Agent 保存后主图变了 | [编辑器](../../frontend/features/agents/agents.js) → [Agents.save](../../backend/src/main/java/local/modelui/agent/Agents.java) → [AgentTemplate.generate](../../backend/src/main/java/local/modelui/agent/AgentTemplate.java) | 区分首次创建、普通保存与显式同步。配置页绑定资源，路由规则在画布连线上编辑 |
| 选错了业务流程 | [GraphRoutes.select](../../backend/src/main/java/local/modelui/workflow/GraphRoutes.java) → [路由边界用例](../../backend/tests/suites/workflows/routing_boundaries.py) | 普通出口可扇出。路由出口先规则、再意图、最后兜底，同类优先级数字小的先试。意图匹配仍缺入参时看 `missingInput` |
| 知识召回与表格导入 | [Knowledge](../../backend/src/main/java/local/modelui/knowledge/Knowledge.java) · [KnowledgeTables](../../backend/src/main/java/local/modelui/knowledge/KnowledgeTables.java) · [导入用例](../../backend/tests/suites/knowledge/knowledge_sheet_import.py) | 场景用于找库。召回看绑定库和内容标签。首张表含公式应返回 422，旧数据与修订保持不变 |
| 线上回答和回归不一致 | [请求导读](../code-map.md) → [调用匹配](../../backend/src/main/java/local/modelui/quality/replay/QualityReplayMatcher.java) | 用 `runId` 查当次图、修订和节点回执。先看实验变量、历史身份、次序与成功状态，再判断复用。日志回放不会重发业务请求 |
| 部署切换或回退 | [switch.py](../../deploy/switch.py) → [隔离测试](../../deploy/tests/test_switch.py) | 主口与额外入口各自核对静态文件和受保护实验。验证脚本优先用测试替身，不直接执行切换 |

区分本地回放、后端试运行和真实上游请求。不要把支付状态当成退款结果。测试默认使用独立数据和替身，保留既有审批、流量和部署配置。

[上手示例](usage.md) · [开发与验证](development.md)

[文档目录](README.md) · [项目约定](../../../AGENTS.md) · [项目首页](../../../README.md)

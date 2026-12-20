# Agent 巡检、回归与发布接口参考

[QualityApi](../../../src/main/java/local/modelui/quality/QualityApi.java) 在 `/api/model-ui/v1/quality` 下提供 **47 个 HTTP 入口**，包括 22 个 GET、23 个 POST 和 2 个 PUT。下表路径均省略此前缀。Q01–Q48 沿用需求编号，其中 **Q38 仅供服务端自动回滚**。末尾的外部平台样例只用于离线校验。

| 任务 | 调用顺序 |
| --- | --- |
| 首次上线与版本核对 | Q47 读取已保存草稿 → Q01 登记稳定版 → Q05 或 Q46 核对版本 |
| 定位一轮会话 | Q02 受理 → Q03 查请求 → Q04 查节点、调用与实际曝光。Q06 结束会话，Q12、Q13 查巡检 |
| 处理问题 | Q07–Q11 维护标准 → Q14 复核 → Q18–Q23 跟踪修复。业务结果另查 Q15–Q17 |
| 验证候选 | Q45 冻结草稿或 Q48 构建恢复候选 → Q24–Q28 回归 → Q31 看准入。共享知识单独核对 Q29、Q30 |
| 分阶段放量 | Q42 预检 → Q32 建实验 → Q35 提审 → Q36 决策 → 上游分组等 Q37 回执 → Q34、Q40、Q41 核实生效与下一档条件 |
| 查单与停流 | Q33 选实验 → Q39 查审批 → Q43 撤销或停止。Q44 追加计划仍需逐档审批 |

桌面调试仍用 [AgentApi](../../../src/main/java/local/modelui/agent/AgentApi.java) 的 `/api/model-ui/v1/agents/{id}/sessions/{s}/turns`。通用运行详情和事件流见 [Api](../../../src/main/java/local/modelui/web/Api.java) 的 `/api/model-ui/v1/request-logs/{id}` 与 `/api/model-ui/v1/runs/{id}/events`，其中 `id` 取 Q02 的 `runId`。要核对线上分流、版本与质量证据，用 Q03、Q04。

## 接入边界

服务前缀由 [ServerSettings](../../../src/main/java/local/modelui/core/ServerSettings.java) 统一定义。[同源检查](../../../src/main/java/local/modelui/Application.java) 对桌面和受信上游都生效。`Host` 必须是服务认可的回环地址和端口。写请求必须携带 `Origin`，值为 `http://` 拼接实际 `Host`。读请求如果携带该头也要匹配。

| 调用方 | 范围 | 服务端核验 |
| --- | --- | --- |
| 桌面 | 43 个管理、读取与审核入口 | 单人模式使用本机身份。团队模式须登录，按成员权限及对象归属核验，证据展示另受权限限制 |
| 受信上游 | 仅 Q02、Q06、Q15、Q37，均为 POST | 四个入口要求来源签名，桌面登录无法替代。Q37 由实验记录确定所属 Agent，其余三项按路径检查 |
| 后端执行器 | 任务领取、风险判断、Q38 | 内部调用。需要手动停流时使用 Q43 |

### 受信上游签名

[QualityAccess](../../../src/main/java/local/modelui/quality/QualityAccess.java) 优先读取 `MODEL_UI_QUALITY_SOURCES_FILE`。仅在路径未配置或为空时使用 `MODEL_UI_QUALITY_SOURCES`。配置以来源名为键。每个来源设置 `key`（至少 16 个字符）、`operations`（数字操作号，例如 `[2,6]`）及 `agents`（允许访问的 Agent ID 数组，`*` 代表全部）。密钥只保存在受信服务端。

1. 设置 `X-Quality-Source` 为来源名，限 1–80 位英文字母、数字、下划线或连字符。`X-Quality-Timestamp` 使用 Unix 秒，允许与服务端相差 300 秒。
2. 取下列六项，按顺序用单个 LF 连接，最后一项后无换行。路径使用服务端收到的完整 URI 路径，包含质量前缀，排除查询字符串。正文摘要使用实际发送的字节，重新序列化 JSON 可能改变签名。
3. 对拼接后的 UTF-8 字节使用来源密钥计算 HMAC-SHA256，将十六进制结果写入 `X-Quality-Signature`。超时重试时更新签名时间，保留原业务时间、幂等键和请求内容。

```text
POST
完整 URI 路径
X-Quality-Source 的值
X-Quality-Timestamp 的值
Idempotency-Key 的小写标准 UUID
SHA-256(原始请求体) 的小写十六进制值
```

Q02 的流量用途由已验签来源的 `trafficPurpose` 决定。[业务统计](../../../src/main/java/local/modelui/quality/data/QualityPopulation.java) 在正常服务中要求 `trafficSource=online` 且 `trafficPurpose=business`。验收、影子和未标注来源分开计数。不能靠在正文里指定用途或事后更改来源配置，把这类历史变成业务放量证据。

### 团队权限

[TeamAccess](../../../src/main/java/local/modelui/access/TeamAccess.java) 按操作检查 Agent 权限，再核对依赖和所属资源。团队模式下 Q03、Q12、Q17、Q19、Q25、Q33、Q39 等列表请明确传 `agentId`。详情页可由资源 ID 反查所属 Agent。没有证据权限时，[TeamEvidence](../../../src/main/java/local/modelui/access/TeamEvidence.java) 会进一步限制返回内容。

| 权限 | 适用入口 |
| --- | --- |
| `view` | 桌面读取。Q29 还需目标知识库的查看权限 |
| `register` | Q01 |
| `review` | Q08–Q11、Q14、Q16、Q24、Q28、Q42。Q42 也接受 `apply` |
| `edit` | Q18、Q21、Q22、Q45、Q48 |
| `publishKnowledge` | Q30 同时检查 Agent 和知识库 |
| `apply` | Q32、Q35、Q44 |
| `view` 和 `approve` | Q36。申请或团队要求分离审批时，申请人自行决策返回 403 `APPROVAL_SEPARATION` |
| `withdraw` 或 `stop` | Q43 按实际流量判断。`activeBps=0` 要求撤销权限，已有流量要求停止权限 |

## 通用报文与重试

- GET 参数放在查询字符串中，每个键只出现一次。POST、PUT 提交 `application/json` 对象，最多 1 MiB。查询参数和正文顶层字段禁止以下划线开头。路径中的资源 ID 如在参数里重复出现，值必须一致。
- **所有写请求**都带 UUID 格式的 `Idempotency-Key`，包括 Q42。成功直接返回 JSON 对象。202 表示已受理，后续状态以相应查询为准。
- 首次成功后，服务按操作者或来源、请求路径、操作和幂等键保存回执。请求结果不明时沿用原键重送。相同键、相同内容读取已保存的回执，改动内容返回 409 `IDEMPOTENCY_CONFLICT`。Q02 另按会话和轮次去重，Q15、Q37 另核对事件号。
- 编辑和决策按下表传 `expectedRevision`，取对应记录的 `revision`。Q36 要同时提供审批与实验修订。冲突时重新读取详情、复核差异，再以新键提交新的决定。
- [通用分页](../../../src/main/java/local/modelui/quality/data/QualityStore.java) 用 `limit` 和 `cursor`，默认 30 条，范围 1–100 条。下一页原样传回 `nextCursor`，筛选变化或游标失效时从首页重查。列表一般返回 `items`，Q04、Q26、Q27 按各自字段分页，Q34 和 Q46 另有说明。
- 时间使用 UTC 的 ISO 8601 字符串，日期过滤含 `from`、不含 `to`。`Bps` 单位为基点，100 表示 1%，10000 表示 100%。表中列出主要字段，选填项和条件限制随行说明。

## 线上受理与请求证据（US1）

| 编号 | 方法与相对路径 | HTTP | 主要输入 | 返回与约束 |
| --- | --- | --- | --- | --- |
| Q01 | `POST /agents/{agentId}/releases` | 201 | `agentRevision, workflowRevision, dependencyDigest, reason` | 用 Q47 的预览登记首个稳定版，理由非空且不超过 2000 字。返回 `releaseId, manifestDigest, revision`。已有稳定版时拒绝替换 |
| Q02 | `POST /agents/{agentId}/sessions/{sessionId}/turns` | 202 | **受信**　`turnId, message, channel, occurredAt`。可选 `userId, upstreamGroup, previousTurnId, turnSequence` | 返回 `runId, sessionId, sessionKey, turnId, releaseId, status, assignment`。Q06 需要其中的 `sessionKey` |
| Q03 | `GET /requests` | 200 | `agentId`。可选 `sessionKey, sessionId, runId, status, trafficSource, releaseId, experimentId, operationId, outcomeId, callId, instancePath, q, from, to` | 分页查请求，按业务发生时间过滤。`selection=1` 只返回已结束且内容未过期的线上请求，供选择回归样本 |
| Q04 | `GET /requests/{runId}` | 200 | 可选 `nodeId, instancePath, callId` | `request, assignment, exposure, graph, graphRef, steps, nodes, edges, calls, gaps, nextCursor`。先节点后调用合并分页，默认 100 条。指定 `callId` 只查调用 |
| Q05 | `GET /agents/{agentId}/releases` | 200 | 可选 `releaseId` | 分页读取已登记版本。指定发布 ID 时列表中的匹配项带 `graph, config`。省略时可核对 `draftChanges` 或 `draftError` |

[Q02](../../../src/main/java/local/modelui/quality/QualityTraffic.java) 用来源、线上标记、渠道、Agent 和渠道会话号 `sessionId` 定位内部 `sessionKey`。`sessionId`、`turnId` 各限 180 字符，`channel` 限 96 字符，`message` 同时受 12000 字符与 UTF-8 编码 16 KiB 两个上限约束。用户 ID 可用字符串或整数，长编号建议使用字符串。首次绑定后更换或省略该标识会返回 409 `SESSION_USER_MISMATCH`。

**顺序与重试**　已受理的同一 `turnId` 先校验正文、身份、分组与顺序字段，一致则返回原运行。切换幂等键不产生新调用。新轮次须等待上一轮结束。重送须保留原始发生时间，避免按网络到达顺序误判。

- 默认将 `occurredAt` 作为业务发生时点，按 UTC 比较，保留原始亚毫秒精度。首次送达的旧轮返回 409 `TURN_OUT_OF_ORDER`。时间相同且未提供前驱时返回 409 `TURN_TIME_AMBIGUOUS`，渠道确认先后关系后可补充 `previousTurnId` 重送。该值必须等于本会话最后受理的轮次号，错误时返回 409 `TURN_PREDECESSOR_MISMATCH`。
- 有连续编号的渠道可从第一轮指定 `turnSequence: 1`，随后每轮加 1。此模式用序号判断先后，仍须提交发生时间。序号已处理返回 409 `TURN_OUT_OF_ORDER`，跳号返回 409 `TURN_SEQUENCE_GAP`，缺少或格式无效返回 400。中途从时间模式切换序号模式返回 409 `TURN_SEQUENCE_MODE`。
- 以上拒绝均不派发动作或更新会话。不能核实原轮发生时间时返回 409 `TURN_TIME_UNKNOWN`，需新建会话并重新核对业务对象。验收见[轮次与派发回归](../../../tests/suites/operations/phase1_conversation.py)。

Q04 的 `assignment` 说明最初分组，`exposure` 说明实际执行，停流覆盖时两者可能不同。`steps` 与 `nodes` 同源，`takenEdges` 与 `edges` 同源。`request.contentExpired` 为真时只核对保留的元数据，过期内容不可用于新建修复、复核或回放。按请求查节点用 Q04 的 `nodeId`，跨请求定位用 [Q03](../../../src/main/java/local/modelui/quality/QualityRequestSearch.java) 的 `callId` 或 `instancePath`。

## 草稿与版本中心（US1、US4、US7）

| 编号 | 方法与相对路径 | HTTP | 主要输入 | 返回与约束 |
| --- | --- | --- | --- | --- |
| Q45 | `POST /agents/{agentId}/draft-candidates` | 201 | `baseReleaseId, agentRevision, workflowRevision, dependencyDigest, reason` | 理由非空且不超过 2000 字。从已保存草稿冻结候选，返回 `candidateId, releaseId, manifestDigest`。基线或草稿发生变化时重新预览 |
| Q46 | `GET /agents/{agentId}/versions` | 200 | 列表可选 `q, sourceKind, cursor, limit`。详情传 `releaseId`，可带 `compareTo` | 列表默认 12 条，最多 50 条。返回 `stableReleaseId, previousStableReleaseId`，有实验占用时带 `occupying`。详情含版本、依赖、差异、回归及实验 |
| Q47 | `GET /agents/{agentId}/draft-preview` | 200 | 无需提交本地编辑 | 返回 `allowedActions, stableReleaseId` 及草稿修订、`dependencyDigest, comparison` 或 `draftError` |
| Q48 | `POST /agents/{agentId}/versions/{releaseId}/restore-candidates` | 201 | `baseReleaseId, dependencyDigest, reason` | 从上一稳定版构建独立恢复候选，继续用当前共享知识。不会立即改变线上版本 |

- Q46 的 `q` 只匹配发布编号或前缀。`sourceKind` 取 `initial`、`draft`、`repair` 或 `restore`。详情查询不能同时带 `cursor, q, sourceKind`，`compareTo` 可传 `stable` 或具体发布编号。
- 版本详情分别取最近 12 个回归批次与实验。`batchCount, experimentCount` 为总数，超出范围时分别通过 `batchFilter.releaseId` 和 `experimentFilter.candidateReleaseId` 进入原列表。审批按其 `reportId` 核对当时的报告，保留 `reportVerified`，最新回归独立展示。实际生效流量只读当前实验回执。
- Q47 返回 `allowedActions.register, edit, review, apply` 控制页面入口。写入仍须服务端独立授权。Q48 使用 Q46 中上一稳定版的 `restore.dependencyDigest`，`baseReleaseId` 为当前稳定版。原因非空且不超过 2000 字。旧预览失效、基线不符、来源无法核对时返回 409。恢复沿用当前共享知识，再走 Q24 回归及实验审批。
- 新批次与报告绑定 `baselineManifestDigest, candidateManifestDigest, targetStandardDigest, gatePolicyDigest`。其中一侧缺项、清单内容漂移或评测依据变化时不得沿用报告。两侧都没有这些字段的旧批次仍按旧证据校验，不用当前草稿回填历史。参见[版本查询](../../../src/main/java/local/modelui/quality/release/QualityVersions.java)、[恢复核对](../../../src/main/java/local/modelui/quality/release/QualityVersionActions.java)和[回归依据](../../../src/main/java/local/modelui/quality/release/QualityVersionProof.java)。

## 标准、巡检与风险处置（US2）

| 编号 | 方法与相对路径 | HTTP | 主要输入 | 返回与约束 |
| --- | --- | --- | --- | --- |
| Q06 | `POST /agents/{agentId}/sessions/{sessionKey}/end` | 202 | **受信**　`eventId, lastTurnId`。可选 `occurredAt` | 返回 `sessionKey, endReason, inspectionId, status`。校验来源和末轮。存在活动轮次时先记录结束信号，等该轮结束再关闭 |
| Q07 | `GET /agents/{agentId}/policy` | 200 | 可选 `standardVersion, draftId, at` | 读取 `revision, policy, drafts, activeVersion, versions, selectedStandard, metricDefinitions`。可回查历史策略或单个草稿 |
| Q08 | `PUT /agents/{agentId}/policy` | 200 | `expectedRevision, sections` | 首次修订为 0。逐段替换已提交的完整区块，未提交的区块保留。返回更新后的策略视图 |
| Q09 | `POST /agents/{agentId}/standards/drafts` | 202 | 可选 `sourceRefs, baseVersion, generationMode, sop, items` | 返回 `draftId, status`。手工模式 `manual` 或直接提供 `items` 时建草稿，否则排队生成。用 Q07 查进度 |
| Q10 | `PUT /agents/{agentId}/standards/drafts/{draftId}` | 200 | `expectedRevision, items`，可选 `sourceRefs` | 返回保存后的草稿及新修订。已发布内容需从旧版本另建草稿 |
| Q11 | `POST /agents/{agentId}/standards/drafts/{draftId}/decisions` | 200 | `expectedRevision, decision`。可选 `reason, effectiveAt` | `approve` 发布标准，`reject` 驳回。提供理由时限 1–2000 字。批准时生成 `standardVersion`，生效时间须晚于上一版本 |
| Q12 | `GET /inspections` | 200 | `agentId`。可选 `inspectionId, sessionId, sessionKey, runId, status, itemId, reason, severity, reviewStatus, from, to` | 分页查会话巡检、选样原因、风险信号和命中的问题 |
| Q13 | `GET /inspections/{inspectionId}` | 200 | 可选 `findingId` | `findings, turns, evidence, standardVersions, actionRecords, outcomes, repairIds`。按问题收窄时仍保留关联轮次 |
| Q14 | `POST /inspections/{inspectionId}/reviews` | 200 | `expectedRevision, findingId, decision`。可选 `reason, evidenceRefs` | 使用巡检记录的修订。`confirm` 确认、`reject` 驳回、`supplement` 补证。返回 `reviewId, effectiveFinding, revision` |

[策略](../../../src/main/java/local/modelui/quality/inspection/QualityPolicy.java) 的 `sections` 支持 `inspection, riskRules, repairMode, outcomeMappings, gates, stageDefaults, replayTargets`。Q10 的每项标准保留唯一 `itemId`、`title`、判定依据（`judge`、`description` 或 `criterion`）及 `evidence`。

[巡检](../../../src/main/java/local/modelui/quality/inspection/QualityInspection.java) 用各轮发生时的有效标准，回归用目标标准。逐轮做规则检查，深检等到 Q06 结束信号或 `inspection.idleSec` 超时，并且所有轮次结束后再执行。风险命中优先，其余会话按 `sampleBps` 抽样。`riskRules` 关联 `itemId, evidenceType, condition, action`，可告警、转复核或回滚。

Q07 返回 `riskConditionVersion=2` 时支持模型判断叠加关键词和次数。模型须判定失败且给出证据。配置的关键词按本轮提问与最终答复合计非重叠命中次数，默认至少一次。关键词、次数和可选字段比较须同时满足。模型的评判说明不计入次数。仅指标规则支持时间窗口，此时 `minCount` 指 B 组有效样本数。无法执行的模型条件在保存时拒绝，已有歧义条件只转人工复核。

## 业务结果核验（US3）

| 编号 | 方法与相对路径 | HTTP | 主要输入 | 返回与约束 |
| --- | --- | --- | --- | --- |
| Q15 | `POST /agents/{agentId}/outcome-events` | 202 | **受信**　`eventId, actionType, operationId, payload`。可选 `occurredAt, sourceVersion` | `payload` 必须是对象。返回 `accepted, duplicate, outcomeId, status`，先于原操作到达可为 `unmatched` |
| Q16 | `POST /outcomes/{outcomeId}/queries` | 202 | `expectedRevision`，可选 `reason` | 按已配置的 GET 接口补查截止期内的待确认结果，返回 `queryId, outcomeId, status`。与自动补查共用活动任务。不得在请求中传目标地址或凭据 |
| Q17 | `GET /outcomes` | 200 | `agentId`。可选 `outcomeId, runId, actionType, operationId, status, experimentId, stageId, source, from, to` | 分页查业务结果。按 `outcomeId` 核对各来源的 `events`、判定和原请求归属 |

[结果映射](../../../src/main/java/local/modelui/quality/inspection/QualityOutcomes.java) 在 Q08 的 `outcomeMappings` 配置业务动作、`operationIdPath, statusPath, statusMap` 与允许的来源。节点、回调和只读补查按 Agent、业务动作和操作号关联。Q15 的正文若也含操作号，必须与外层 `operationId` 一致。模拟、调试和回放来源不能写入真实回执。相同来源的事件号重送应保留原始内容，冲突返回 409。


## 归因、方案审核与候选构建（US4）

| 编号 | 方法与相对路径 | HTTP | 主要输入 | 返回与约束 |
| --- | --- | --- | --- | --- |
| Q18 | `POST /agents/{agentId}/repairs` | 202 | `findingIds` 或 `dependencySelection`。可选 `baseReleaseId, evidenceRefs, cases, targetStandardVersion` | 问题最多 50 个，须属于本 Agent 且结论有效。默认基线为当前稳定版。返回 `repairId, repairMode, policyRevision, status` |
| Q19 | `GET /repairs` | 200 | `agentId`。可选 `inspectionId, status, repairMode, from, to` | 分页查任务。`selection=1` 可配合 `q` 查候选摘要，包含草稿及恢复候选 |
| Q20 | `GET /repairs/{repairId}` | 200 | 无需额外参数 | 读取任务、归因、方案、`proposalDigest`、尝试记录、候选和回归批次，字段随状态补齐 |
| Q21 | `POST /repairs/{repairId}/decisions` | 200 | `expectedRevision, proposalDigest, decision, reason` | `approve` 批准按当前方案构建和跑测，`reject` 驳回。此决定不产生线上流量 |
| Q22 | `POST /repairs/{repairId}/retries` | 202 | `expectedRevision, reason`，可选 `failedStep` | 仅能从记录中的失败步骤恢复，保留原 `repairId` 并更新 `attempt` |
| Q23 | `GET /candidates/{candidateId}` | 200 | 无需额外参数 | 候选详情包括 `changes, dependencies, availableUpgrades, batchIds`。涉及知识时用 `knowledgeChangeId` 继续查 Q29 |

[修复任务](../../../src/main/java/local/modelui/quality/repair/QualityRepairs.java) 创建时冻结 `repairMode` 与策略修订。`confirm` 要求先确认方案，`auto` 自动构建和跑测。切换策略仅影响新任务。Q18 对同一组问题去重，Q20 用于核对原模式、审核状态及恢复记录。共享知识另行发布，其他资源的候选按 Agent 独立升级。

## 控制变量回归（US5）

| 编号 | 方法与相对路径 | HTTP | 主要输入 | 返回与约束 |
| --- | --- | --- | --- | --- |
| Q24 | `POST /agents/{agentId}/replays` | 202 | `candidateId, baselineReleaseId, cases`。可选 `targetStandardVersion, selectedNodes`，知识影响回归带 `impactId` | 返回 `batchId, status, acceptedCount, gaps`。基线和候选使用同批样本、同一目标标准。省略标准时取当前已生效版本，无可用标准则拒绝手工回归 |
| Q25 | `GET /replays` | 200 | `agentId`。可选 `candidateId, releaseId, status, from, to` | 分页查批次。`selection=1` 配合 `q` 查已完成且有关联准入报告的普通批次，仍需 Q31 确认准入 |
| Q26 | `GET /replays/{batchId}` | 200 | 可选 `itemId, status` | 按条件分页返回 `cases, nextCursor`，另带批次状态、完成数、目标标准、缺口和可用的 `gateId` |
| Q27 | `GET /replays/{batchId}/cases/{caseId}` | 200 | 可选 `callId` | `baseline, candidate, originalRunId, scores, evidenceRefs`。顶层 `decisions` 合并两侧调用分页，通过 `nextCursor` 续查 |
| Q28 | `POST /replays/{batchId}/cancel` | 200 | `expectedRevision, reason` | 仅 `queued` 或 `running` 批次可取消。保留已完成记录，取消的批次不可用于提审 |

[手工批次](../../../src/main/java/local/modelui/quality/replay/QualityReplay.java) 提交 1–1000 个 `cases`，先检查数量再去重。取同 Agent 已结束、内容未过期的线上 `runId`（字符串或含该字段的对象）。知识影响回归另可传已登记的 `sampleRef`，同一项不能同时传两种标识。自动影响回归按每段 100 对处理，统计保留完整分母。

`selectedNodes` 可以传节点 ID 或带 `nodeId` 的对象。传 `nodePath` 数组时取末项，可附 `workflowId` 校验归属。完整草稿或恢复快照的变更节点、知识变更涉及的检索节点，以及自动任务中的受影响节点都会由服务补选。核对 Q26 的实际变量集合后，再解释 [Q27 的逐次判定](../../../src/main/java/local/modelui/quality/replay/QualityReplayMatcher.java)。

| 判定顺序 | 下游得到的结果 | Q27 证据 |
| --- | --- | --- |
| 主动选中该节点 | 重新执行本次配置，每次工具调用仍受回放隔离限制 | `reason=selected` |
| 未选中，匹配同一历史调用，入参 MD5 一致、模型策略核对通过且有可用返回 | 只复用原返回并保留新上下文，即使上一步模拟写入同一对象 | `resultSource=history`、`reason=matched`、`historicalCallId` |
| 未选中但入参或相关模型策略变化，或历史没有可用结果 | 在当前路径执行，然后逐次判断下游 | `reason=changed / missing`，记录实际来源 |
| 上述需执行操作涉及写入或读写性质未知 | 使用隔离服务。无可用隔离服务时由大模型模拟响应并继续目标流程。模拟失败标明缺证或失败 | `resultSource=sandbox / simulated`，保留模拟依据、参数、工具返回及影响的评测项 |

先用节点、调用类型、目标、轮次、实例和同轮出现顺序定位历史采用的尝试，再核对入参和可复用状态。模型节点还会比较涉及工具策略的冻结配置。即使模型请求体完全相同，工具调用模式、备用模型绑定或工具执行要求变化也可能导致 `reason=changed`。[回放执行](../../../src/main/java/local/modelui/quality/replay/QualityReplayModel.java)仍按本侧授权和工具参数校验整批调用。选中整个模型节点也选中其内部的工具调用。写操作即使经模拟，后续未选中的同参查询仍可复用历史。`replayTargets` 按 `resourceId, revision, access` 绑定读写性质，隔离目标另用 `sandboxId, sandboxRevision`。模拟返回可以验证决策和参数处理，涉及真实履约的评测项仍需相应业务凭据。

## 共享知识与首次准入（US6）

| 编号 | 方法与相对路径 | HTTP | 主要输入 | 返回与约束 |
| --- | --- | --- | --- | --- |
| Q29 | `GET /knowledge-changes/{knowledgeChangeId}/impact` | 200 | 可选 `agentId` 缩小引用方展示范围 | `impactId, impactDigest, revision, references, referenceCount, results, batchIds, canPublish`。未发布时检查 `stale` |
| Q30 | `POST /knowledge-changes/{knowledgeChangeId}/publish` | 200 | `expectedRevision, impactId, impactDigest, batchIds, reason` | 重新校验全部引用方及对应回归，成功返回 `publishedAt, affectedAgents, changedItems`。影响范围变化须重新核对 |
| Q31 | `GET /gates/{gateId}` | 200 | 可选 `itemId` | `decision, reportDigest, checks, blockingCases, valid, stale, sampleCount, callSources`。按项过滤只影响展示，样本统计和签名仍基于整批 |

[知识影响](../../../src/main/java/local/modelui/quality/release/QualityKnowledgeImpact.java) 覆盖所有引用方及受影响路径。提交前用未缩小范围的 Q29 核对全部 `batchIds`。Q30 的 `expectedRevision` 取自知识变更记录。服务先校验与准备向量，再在[发布事务](../../../src/main/java/local/modelui/quality/release/QualityKnowledgePublish.java)里复核。发布后各引用方共同读取更新内容，单个 Agent 切换版本不回退共享知识。

[准入报告](../../../src/main/java/local/modelui/quality/release/QualityGates.java) 分开判断 `decision=pass` 和 `valid=true`。Q08 的 `gates` 按 `itemId` 选择 `must`、`threshold` 或 `observe`。已验证通过率的分母是通过数与失败数之和，验证覆盖率的分母是适用样本数。分母为零时对应比例为空。缺少必需证据时须先补测，旧报告失效时先查 `reason`。

## 分流、审批与回滚（US7）

| 编号 | 方法与相对路径 | HTTP | 主要输入 | 返回与约束 |
| --- | --- | --- | --- | --- |
| Q32 | `POST /agents/{agentId}/experiments` | 201 | `candidateId, baselineReleaseId, gateId, routingMode, stages`。可选 `name, policyRevision, reportDigest, groupMapping, upstreamSource, upstreamCapabilities` | 重新校验准入和阶段配置。新实验 `activeBps=0`，返回 `experimentId, revision, status, stages` |
| Q33 | `GET /experiments` | 200 | `agentId`。可选 `experimentId, candidateId, candidateReleaseId, status, from, to` | 分页查实验。`overview=1` 改查该 Agent 的发布概况，可能含 `latestPassed, occupying` |
| Q34 | `GET /experiments/{experimentId}` | 200 | 默认查详情。下一页曝光传 `beforeExposureId` | 详情含 `stages, approvals, activeBps, canStop, canAppendStages` 等。曝光每次最多 200 条，续页仅返回曝光相关字段 |
| Q35 | `POST /experiments/{experimentId}/approvals` | 201 | `expectedRevision, stageId, fromBps, targetBps, reportDigest` | 用实验修订提交下一档申请。首次取 Q31 的摘要，后续取 Q41 的摘要。返回 `approvalId, status, revision` |
| Q36 | `POST /approvals/{approvalId}/decisions` | 200 | `expectedRevision, experimentRevision, decision, reason` | 从 Q39 读取审批与实验两个修订。`approve` 批准当次变更，`reject` 保持当前比例。理由非空且不超过 2000 字 |
| Q37 | `POST /experiments/{experimentId}/effects` | 200 | **受信**　`eventId, effectId, stageId, sourceRevision, targetBps`，可选 `occurredAt` | 仅适用于上游分组。核对指令、来源、阶段和修订。读取 `applied, activeBps` 和未生效时的 `reason` |
| Q39 | `GET /approvals` | 200 | `agentId`。可选 `experimentId, approvalId, status, from, to` | 分页查实验审批，包含 `expectedRevision, experimentRevision`。与修复方案审核及工作流人工节点分别处理 |
| Q43 | `POST /experiments/{experimentId}/stop` | 200 | `expectedRevision, reason` | 未放量时撤销为 `cancelled`，运行时停止为 `stopped`。候选流量归零，旧审批失效，`closure` 留存原因和此前比例 |
| Q44 | `POST /experiments/{experimentId}/stages` | 201 | `expectedRevision, reason, stages`，建议附 `policyRevision` | 最后一档已生效且无待批申请时可追加更高的递增比例。返回实验详情及 `planChanges`。新档位仍分别审批 |

### 如何确认已生效

1. `routingMode=user_hash` 按实验和稳定用户 ID 确定性分桶，Q36 批准后本地生效。`routingMode=upstream` 由 Q02 传 `upstreamGroup={experimentId,groupKey,sourceRevision}`，按 `groupMapping` 映射到 A/B，Q36 批准后须等 Q37 生效回执。
2. 首次分流缺少有效标识时，整场排除并沿用稳定版本，后续补传标识也不会中途入组。用 [Q04](../../../src/main/java/local/modelui/quality/traffic/QualityRouting.java) 对照原始分组与实际执行版本。
3. Q37 收到 200 仍要确认 `applied`。`stale_effect` 表示指令失效，`stale_report` 表示准入依据变化。重复事件读取原回执，当前流量以 Q34 为准。
4. Q34 用 `exposureTotal` 看曝光总数。若有 `nextExposureId`，将其作为下一次的 `beforeExposureId`。阶段指标的有效样本量按 Q40 统计。每次扩大流量都需批准，100% 实际生效后才登记新的稳定版。

### Q38 内部自动回滚

[风险判断](../../../src/main/java/local/modelui/quality/traffic/QualityRisk.java) 根据已配置规则和实际业务曝光触发[实验回滚](../../../src/main/java/local/modelui/quality/traffic/QualityExperiments.java)。Q38 没有 HTTP 路由。回滚后候选流量归零，旧审批与在途指令失效，迟到的 Q37 无法恢复流量。已发出的业务写入仍需通过 Q17 核对结果。

刚晋升的稳定版若仍在服务，严重风险仍可能触发自动回滚。以该版本为基线的下一场实验也会被停流或失效。若由人工发起版本恢复，走 Q46、Q48 和新的回归审批。

## 阶段指标与建议（US8）

| 编号 | 方法与相对路径 | HTTP | 主要输入 | 返回与约束 |
| --- | --- | --- | --- | --- |
| Q40 | `GET /experiments/{experimentId}/stages/{stageId}/metrics` | 200 | 可选 `metricId, from, to` | 对已生效阶段返回 `asOf, metrics, excludedCount, missingSamples, remainingSec`。筛选只影响本次展示 |
| Q41 | `GET /experiments/{experimentId}/stages/{stageId}/recommendation` | 200 | 无需额外参数 | 使用完整阶段统计，返回 `reportDigest, ruleRevision, decision, metrics, missingSamples, remainingSec, nextStageId`。不自动放量 |
| Q42 | `POST /agents/{agentId}/stage-checks` | 200 | `routingMode, stages`。可选 `policyRevision, upstreamCapabilities` | 返回 `effectiveStages, policyRevision, errors, warnings`。即使 HTTP 200 也要检查 `errors`，Q32 保存时再次核验 |

[阶段校验](../../../src/main/java/local/modelui/quality/traffic/QualityStageRules.java) 要求 `stages[].targetBps` 为严格递增的正整数，上限 10000。`stageDefaults` 提供默认指标，`stages[].metrics` 可覆盖。比例指标的 `absoluteLimit` 用 0–100，`maxRegressionBps` 用基点，耗时指标的 `maxRegressionValue` 与原指标单位一致。上游按独立用户计数时需声明可用的去重依据。

计时从实际生效开始。按 `minSamplesPerArm` 和 `minObservationSec` 核对样本与观察时长。`observe` 表示证据不足或尚无决策阈值，`hold` 表示暂不扩大，`recommend` 只代表可以进入下一步提审。Q35、Q36 仍会复核最新报告。

## 请求和响应示例

以下均为合成数据，省略凭据与通用头。Q02 使用上游已分组的输入，实际发布版本由服务端解析。以下编号、修订与摘要只说明格式，实际调用请取自对应查询。

```json
{
  "turnId": "00000000-0000-4000-a000-000000000001",
  "message": "请查一下这笔退款进度。",
  "channel": "support",
  "occurredAt": "2026-12-11T02:00:00Z",
  "upstreamGroup": {
    "experimentId": "00000000-0000-4000-a000-000000000002",
    "groupKey": "B",
    "sourceRevision": 3
  }
}
```

Q15 从已配置的支付来源收到一笔退款的终态，例中的 `statusPath` 为 `payload.status`。

```json
{
  "eventId": "pay-8432-2",
  "actionType": "refund",
  "operationId": "R-8432",
  "occurredAt": "2026-12-11T02:20:00Z",
  "sourceVersion": 2,
  "payload": {"status": "credited"}
}
```

Q27 的 `decisions` 中一条未选中节点的调用判定节选。实际 MD5 应由服务端计算，下列为示例字符串。

```json
{
  "callId": "00000000-0000-4000-a000-000000000003",
  "nodePath": ["lookupCoupons"],
  "selected": false,
  "inputMd5": "a4ed241ea8b0c8f627425680aff5ba31",
  "historicalInputMd5": "a4ed241ea8b0c8f627425680aff5ba31",
  "historicalCallId": "00000000-0000-4000-a000-000000000004",
  "reason": "matched",
  "resultSource": "history",
  "result": {"count": 0}
}
```

Q35 在 5% 已生效后提交 20% 的申请。承载 `reportDigest` 的完整阶段报告来自 Q41。

```json
{
  "expectedRevision": 7,
  "stageId": "00000000-0000-4000-a000-000000000005",
  "fromBps": 500,
  "targetBps": 2000,
  "reportDigest": "2d0467bf954f49ef499c85a61bd7d227374fdaeeb77b799715970fbb4e8b8a23"
}
```

Q36 使用新幂等键尝试决定已因回滚失效的申请时，返回 HTTP 409。重复查询已成功的旧决定可命中原回执，当前状态应读 Q34。

```json
{
  "error": {
    "code": "APPROVAL_STALE",
    "message": "实验已停止或原申请已失效。"
  }
}
```

## 错误处理

[错误对象](../../../src/main/java/local/modelui/core/ApiError.java) 包含 `error.code` 和 `error.message`，可选 `path, nodeId, edgeId, currentRevision` 等详情。只有实际收到的字段才可用于恢复。桌面调用见 [workspace-api.js](../../../../frontend/shared/api/workspace-api.js)。

| HTTP | 典型代码 | 调用方处理 |
| --- | --- | --- |
| 400、413、415 | `INVALID_REQUEST`、`LIMIT_EXCEEDED`、`UNSUPPORTED_MEDIA_TYPE` | 检查参数、UUID、游标、大小和正文类型。游标失效时从第一页重查 |
| 401、403、404 | `TEAM_LOGIN`、`ORIGIN_DENIED`、`SOURCE_DENIED`、`APPROVAL_SEPARATION`、`RESOURCE_NOT_FOUND` | 区分登录、同源、来源签名及操作权限，再核对资源归属 |
| 409 | `TURN_ACTIVE`、`SESSION_ENDED`、`SESSION_USER_MISMATCH` | 等待上一轮结束，或按身份与渠道记录重新确认会话 |
| 409 | `IDEMPOTENCY_CONFLICT`、`REVISION_CONFLICT`、`SOURCE_CHANGED` | 核对原操作与当前修订，禁止自动覆盖新配置 |
| 409 | `GATE_BLOCKED`、`IMPACT_CHANGED`、`APPROVAL_STALE`、`EXPERIMENT_STOPPED` | 回读准入报告、知识影响或实验状态，核对是否需要补测和重新提审 |
| 422 | `MAPPING_INVALID`、`UNSAFE_TARGET`、`METRIC_UNAVAILABLE` | 修正回执映射、只读补查目标或阶段指标 |
| 429 | `RUN_CAPACITY` | 等队列容量恢复，使用相同幂等键重试 |

## 内部事件与外部平台对接建议

以下为协作设计，当前服务没有对外开放这些事件或命令的通用 HTTP 接口。在 `helm/backend` 可运行 `python3 -B -m tests.suites.quality.quality_partner_contract`。[离线契约测试](../../../tests/suites/quality/quality_partner_contract.py) 仅读取末尾 SC-010 样例，验证字段、去重和关联，不连接外部平台。

建议内部事件采用 `eventId, kind, agentId, aggregateId, revision, occurredAt, causationId, payloadRef`。事务提交后消费。按 `eventId` 幂等、按聚合修订校验顺序。消费者重启后读取未完成任务，已完成步骤沿用结果。下表给出拟议的最小衔接方式。

| 事件 | 下游消费 |
| --- | --- |
| `turn.accepted / call.finished / turn.finished` | 记录版本、节点与逐调用证据，逐轮检查，归集节点回执 |
| `session.ended / inspection.completed` | 对入选会话执行整场深检，创建问题记录和归因任务 |
| `outcome.updated / risk.matched` | 更新关联评测与原曝光统计，按规则执行告警、复核或 Q38 |
| `proposal.confirmed / candidate.built / replay.finished` | 按冻结模式构建候选，运行回归，产出准入报告 |
| `stage.approved / stage.applied / experiment.rolledBack` | 按批准范围切流，记录生效与实际曝光，拒绝过期指令 |

外部平台对接的建议协议以 `sourceSystem, environment, schemaVersion, eventId, correlationId, occurredAt` 包裹会话和轮次、带版本的节点与连线、逐次调用和审批、业务回执、实验及实际曝光。双方通过 `externalAgentId, externalRunId, sourceRevision, artifactDigest` 对齐资产和执行记录。Model UI 负责巡检、自动归因、修复建议、审批、测试调度与评估。外部平台接收带幂等命令编号和目标修订的候选构建、隔离回归、切流和回滚命令，回传实际构建物、任务与分组结果。首期用本地样例核对字段可表达性，实际接口和能力留待接入时核实。

### SC-010 · 外部平台静态契约样例

以下为虚构的隔离数据。外部标识保留原格式，导入时按来源系统、环境和资源类别建立到内部 UUID 的映射。示例中的证据引用指向测试样例中的受控内容，实际传输可按单个事件拆包。

```json
{
  "schemaVersion": 1,
  "sourceSystem": "company-fixture",
  "environment": "isolated",
  "eventId": "evt-0042",
  "correlationId": "inspection-42",
  "occurredAt": "2026-12-11T02:20:00Z",
  "externalAgentId": "aftercare",
  "externalRunId": "run-2",
  "sessionId": "session-1",
  "turnId": "turn-2",
  "sourceRevision": 17,
  "releaseId": "candidate-release-9",
  "artifactDigest": "sha256:2d0467bf954f49ef499c85a3360f2217374fdaeeb77b799715970fbb4e8b8a23",
  "trace": {
    "workflowId": "refund-review",
    "nodeId": "lookup",
    "instancePath": ["main", "refund-review", "lookup", "1"],
    "edgeId": "to-response",
    "sourceRef": "lookup.outputs.state",
    "callId": "refund-call-2",
    "attemptId": "attempt-1",
    "selectedAttempt": true,
    "inputRef": "fixture/lookup-request",
    "responseRef": "fixture/lookup-accepted",
    "resultSource": "simulated"
  },
  "outcome": {
    "actionType": "refund",
    "operationId": "R-8432",
    "status": "succeeded",
    "occurredAt": "2026-12-11T02:20:00Z"
  },
  "exposure": {
    "experimentId": "experiment-3",
    "stageId": "stage-2",
    "arm": "B",
    "releaseId": "candidate-release-9",
    "executedAt": "2026-12-11T02:00:00Z"
  }
}
```

核对时从 `correlationId` 串起问题、修复、回归和审批，沿 `externalRunId` 找到节点和实际调用，沿 `operationId` 关联业务回执。候选构建、回归、放量与回滚命令分别携带 `commandId, correlationId, kind, targetRevision, artifactDigest`，放量另附 `approvalId, stageId, targetBps`。回执按 `commandId` 返回执行状态、生效时间、实际版本和证据引用。相同 `eventId` 重送一次，样例仍只产生一条对应事实。`isolated` 和 `simulated` 标识应贯穿整次核验。

# Agent 巡检、回归与发布接口参考

**用途**　接口设计与实现对照，供后端、桌面端与验收人员共用。Q01–Q48 含 47 个 [HTTP 入口](../../../src/main/java/local/modelui/QualityApi.java)和 Q38 内部回滚。下文保留契约目标，字段是否实际返回以对应实现和联调证据为准。

## 接入边界

新增前缀 `/api/model-ui/v1/quality`。下文所有操作路径都相对于该前缀。现有 `/api/model-ui/v1/agents/{id}/sessions/{s}/turns` 仍用于调试，`/api/model-ui/v1/request-logs/{runId}` 与 `/api/model-ui/v1/runs/{runId}/events` 继续提供运行详情和事件流。新增审核、回归、发布记录通过稳定标识关联运行，独立于现有运行清理周期。旧请求缺少调用证据时返回缺失原因。[实际入口](../../../src/main/java/local/modelui/AgentApi.java) · [运行与事件](../../../src/main/java/local/modelui/Api.java) · [历史快照](../../../src/main/java/local/modelui/Runs.java)

| 调用方 | 可访问的操作 | 鉴别与数据归属 |
| --- | --- | --- |
| 本机桌面 | 除专用接入和内部操作以外的管理、查询与审批 | 使用现有回环主机和同源写入校验。操作者由服务端记录，按单人或团队模式核对身份与权限。客户端传入的审批人、流量来源、终态和实际曝光均拒绝采信 |
| 受信接入适配器 | Q02、Q06、Q15、Q37 | 首期在本机隔离环境验证。按来源授权可写的 Agent、操作和回传通道。接入层补充服务端身份和来源，不对普通桌面开放业务回执或分组伪造能力 |
| 后端调度器 | 任务派发、结果归集、Q38 自动回滚 | 直接调用领域服务。Q38 为内部命令，禁止浏览器通过 HTTP 触发。内部事件与面向用户的审批动作使用独立权限 |

**接入提案**　保留现有 `Application.boundary` 回环和同源限制。对受信适配器再校验 `X-Quality-Source`、`X-Quality-Timestamp`、`X-Quality-Signature`。签名建议采用来源专属服务端密钥，对 HTTP 方法、完整规范路径、来源、时间、幂等键和原始报文摘要按固定顺序签名。校验时限与允许的来源由部署配置提供。时间窗内重送同一事件仍须去重。只保存来源标识和校验结论。隔离验收使用独立数据目录和测试凭据，模拟回执仅计入该环境的验证报告。[同源边界](../../../src/main/java/local/modelui/Application.java)

**新旧读取入口。** 对线上运行复用同一套脱敏投影，覆盖原请求与节点列表、关键词检索、运行详情、审批、断点载荷、时间线和事件流。搜索索引只包含允许展示的内容。释放后的旧运行用 Q04 的归档证据呈现，保留缺失原因。

## 通用报文与重试

- 请求体为 `application/json`，沿用单次 1 MiB 限制。成功直接返回对象。新建资源用 201，异步受理用 202 并返回可查询的资源 ID，读取和已完成操作用 200。业务字段用 lowerCamelCase，内部资源 ID 使用 UUID，外部事件与操作号按来源保留，节点与连线 ID 保留图内原值。时间使用 UTC 的 RFC 3339 字符串。比例字段名以 `Bps` 结尾时，100 表示 1 个百分点，10,000 表示 100%。
- 使用[通用分页](../../../src/main/java/local/modelui/QualityStore.java)的列表默认 30 条，最多 100 条。按各入口支持的条件过滤，响应为 `{items,nextCursor}`，末页 `nextCursor=null`。游标绑定过滤条件及上页末项，失效时须重新查询。当前同毫秒内按原行顺序区分先后。日期筛选采用 `from` 含、`to` 不含。Q04 的节点与调用合并分页默认 100 条，Q34 的近期曝光摘录见下文。操作入口按对象实际状态展示，执行前服务端再次核对。
- 外部写入携带 UUID 格式的 `Idempotency-Key`。按调用方、操作、资源与幂等键保存规范化请求摘要及结果指针。先验证调用方，再识别重送，最后校验当前修订。相同内容重送返回首次结果和相同资源 ID。相同键不同内容返回 409。Q02 还按轮次、Q15/Q37 按来源与事件编号去重。冲突不能重复派发动作。
- 编辑和决策请求带 `expectedRevision`，新建配置从 0 开始。响应含 `revision`。多主体操作另附被核对的源修订和候选指纹。首次成功在同一事务写入状态、审计和待处理事件。后台任务可重试，消费按事件 ID 与任务步骤去重。对外写入超时先查原业务回执，未知时停止重发。
- 默认返回脱敏摘要和证据 ID。大体积对话、调用参数与候选补丁按需分页。密钥、签名、供应方认证头、完整用户 ID 和模型配置文件内容均排除在响应、普通日志与导出字段之外。实际调用的输入在脱敏前于服务端规范化，供 MD5 比较使用。[错误对象](../../../src/main/java/local/modelui/ApiError.java) · [桌面请求封装](../../../../frontend/workspace-api.js)

## 操作索引

Q02 在首次收到明确的用户标识后绑定当前会话。更换或省略已绑定的标识返回 409 `SESSION_USER_MISMATCH`，调用方应核对身份或另建会话。首次分流时缺少标识的会话后补身份也不会进入实验。长编号建议使用字符串。

表格中 `{a}` 表示 `agentId`，Q02 中的 `{s}` 表示渠道原会话号 `sessionId`，与受信来源、线上标记、渠道、Agent 共同定位唯一内部键 `sessionKey`。不同环境的隔离不能只靠请求体中的环境名称。Q06、Q03 与 Q12 使用该内部键，已结束信号的同键重送按原结果返回。`inspectionId` 在未建检查任务时可为空。其余花括号参数与报文字段同名。`GET` 行按查询参数列出输入。写入行列出业务字段，幂等键、修订和接入鉴别采用上文约定。

### US1　线上受理与可追溯请求 · QualityTrafficApi

| 编号 | 故事 | 方法与路径 | 主要输入 | 返回与约束 |
| --- | --- | --- | --- | --- |
| Q01 | US1 | `POST /agents/{a}/releases` | `agentRevision, workflowRevision, dependencyDigest, reason` | 201，`releaseId, manifestDigest, revision`。人工确认已有稳定基线，冻结主图、子流程及独立升级资源。已存在基线时拒绝借此替换，后续切版走 Q35–Q38 |
| Q02 | US1 | `POST /agents/{a}/sessions/{s}/turns` | `turnId, message, channel, occurredAt`，可带 `userId, upstreamGroup, turnSequence, previousTurnId` | 202，`runId, sessionId, sessionKey, turnId, releaseId, status, assignment`。首轮原子创建线上会话并确定实验资格。已有未完轮次时返回 409，重送原轮次返回原运行 |
| Q03 | US1 | `GET /requests` | `agentId, sessionKey, runId, outcomeId, operationId, releaseId, experimentId, trafficSource, status, q, from, to` | 分页返回请求、会话、实际发布版本、实验、来源和可回放程度，检索脱敏字段。业务操作号仅供已授权的精确定位，页面不将其保留在深链中 |
| Q04 | US1 | `GET /requests/{runId}` | 可选 `nodeId, callId, cursor` | `request, assignment, exposure, graphRef, nodes, edges, calls, gaps, nextCursor`。可从调用追溯原连线、字段位置和修订。旧数据缺口用 `gaps` 指明 |
| Q05 | US1 | `GET /agents/{a}/releases` | 可选 `releaseId` | 返回稳定版、可恢复发布清单、源修订、依赖指纹、共享库 ID 和独立资源升级提示。按 ID 读取时可查看完整清单 |
| Q45 | US4 | `POST /agents/{a}/draft-candidates` | `baseReleaseId, agentRevision, workflowRevision, dependencyDigest, reason` | 201，返回 `candidateId, releaseId, manifestDigest`。要求编辑及依赖查看权限。只从服务端保存的草稿构建，同一基线下不同草稿可分别冻结，同一草稿重试返回原候选。 |
| Q46 | US1、US7 | `GET /agents/{a}/versions` | 列表可带 `q, sourceKind, cursor, limit`。详情用 `releaseId`，可带 `compareTo` | 200，返回 `stableReleaseId, previousStableReleaseId` 和当前实验摘要 `occupying`（如有）。列表为 `items, nextCursor`，详情为 `version, manifest, dependencies, comparison, batches, experiments, restore` |
| Q47 | US4 | `GET /agents/{a}/draft-preview` | 不接收本地编辑内容 | 200，返回 `allowedActions, stableReleaseId`，以及已保存的修订、`dependencyDigest, comparison` 或 `draftError`。供 Q01、Q45 再次核对 |
| Q48 | US4、US7 | `POST /agents/{a}/versions/{releaseId}/restore-candidates` | `baseReleaseId, dependencyDigest, reason` | 201，创建独立恢复候选，返回 `candidateId, releaseId, sourceKind, restoreFromReleaseId, manifestDigest`。不改草稿、当前稳定版或流量 |

**版本中心**　 Q46 的 `q` 为完整版本 ID 或编号前缀，`sourceKind` 可选 `initial, draft, repair, restore`。默认 12 条，允许 1 至 50。游标绑定权限范围、Agent 与检索条件，按创建时间及同毫秒写入顺序倒序。详情不能同时带检索词、来源或游标。对照目标可为 `stable` 或同一 Agent 的版本 ID，默认取所选版本的构建基线，缺失时尝试当前稳定版。没有可比较的基线时不生成虚构差异。

- 版本详情分别取最近 12 个回归批次与实验。`batchCount, experimentCount` 为总数，超出范围时分别通过 `batchFilter.releaseId` 和 `experimentFilter.candidateReleaseId` 进入原列表。审批按其 `reportId` 核对当时的报告，保留 `reportVerified`，最新回归独立展示。实际生效流量只读当前实验回执。
- Q47 返回 `allowedActions.register, edit, review, apply` 控制页面入口。写入仍须服务端独立授权。Q48 使用 Q46 中上一稳定版的 `restore.dependencyDigest`，`baseReleaseId` 为当前稳定版。原因非空且不超过 2000 字。旧预览失效、基线不符、来源无法核对时返回 409。恢复沿用当前共享知识，再走 Q24 回归及实验审批。
- 新批次与报告绑定 `baselineManifestDigest, candidateManifestDigest, targetStandardDigest, gatePolicyDigest`。其中一侧缺项、清单内容漂移或评测依据变化时不得沿用报告。两侧都没有这些字段的旧批次仍按旧证据校验，不用当前草稿回填历史。参见[版本查询](../../../src/main/java/local/modelui/QualityVersions.java)、[恢复核对](../../../src/main/java/local/modelui/QualityVersionActions.java)和[回归依据](../../../src/main/java/local/modelui/QualityVersionProof.java)。

Q05 的 `draftChanges` 给出配置、节点、连线、顺序和工具差异。依赖失效返回 `draftError`，禁用首次登记和候选构建。主图来源受损返回 422，越权返回 403。保存后又修改了草稿或依赖时，提交旧预览返回 409。Q45 不改变当前稳定版、审批状态或实验分流。
Q04 返回 `request.contentExpired` 时只展示可核对的元数据，过期证据不可用于新建修复、复核或回放。

**Q02 顺序与重试。** 按来源、渠道、Agent、外部会话隔离。已受理的同一 `turnId` 先校验正文、身份、分组与顺序字段，一致则返回原运行。切换幂等键不产生新调用。新轮次须等待上一轮结束。重送须保留原始发生时间，不能把到达时间当成发生时间来更新旧订单。

- 默认将 `occurredAt` 作为业务发生时点，按 UTC 比较，保留原始亚毫秒精度。首次送达的旧轮返回 409 `TURN_OUT_OF_ORDER`。时间相同且未提供前驱时返回 409 `TURN_TIME_AMBIGUOUS`，渠道确认先后关系后可补充 `previousTurnId` 重送。该值必须等于本会话最后受理的轮次号，错误时返回 409 `TURN_PREDECESSOR_MISMATCH`。
- 有连续编号的渠道可从第一轮指定 `turnSequence: 1`，随后每轮加 1。此模式用序号判断先后，仍须提交发生时间。序号已处理返回 409 `TURN_OUT_OF_ORDER`，跳号返回 409 `TURN_SEQUENCE_GAP`，缺少或格式无效返回 400。中途从时间模式切换序号模式返回 409 `TURN_SEQUENCE_MODE`。
- 以上拒绝均不派发动作或更新会话。不能核实原轮发生时间时返回 409 `TURN_TIME_UNKNOWN`，需新建会话并重新核对业务对象。验收见[轮次与派发回归](../../../tests/phase1_conversation.py)。

`assignment` 包含 `experimentId, stageId, routingMode, arm, reason, assignedReleaseId`。尚无实验时该对象为空。`exposure` 记录实际执行的 `releaseId, executedAt, stageId, overrideReason`。因停流发生覆盖时同时展示原组别与实际执行版本。请求只接收分组依据，最终执行版本由服务器选择。

`calls[]` 至少含 `callId, attemptId, parentCallId, nodePath, instancePath, branchId, targetId, round, attempt, selectedAttempt, inputMd5, inputRef, responseRef, status, resultSource, effect, startedAt, endedAt`。`nodePath` 从主图到子图逐级记录工作流和节点 ID。完整参数、历史返回与源版本的可用性分别标注。受理时固定发布清单，避免运行途中的编辑改变已选版本。历史快照可回查当时的知识命中与分数，线上检索按共享库当前已发布内容执行。

### US2　标准、巡检与风险处置 · QualityInspectionApi

| 编号 | 故事 | 方法与路径 | 主要输入 | 返回与约束 |
| --- | --- | --- | --- | --- |
| Q06 | US2 | `POST /agents/{a}/sessions/{sessionKey}/end` | `eventId, occurredAt, lastTurnId` | 202，`sessionKey, endReason, inspectionId, status`。校验来源、环境、Agent 和末轮。跨来源拒绝，错末轮返回 409。活动轮次先记信号，真正结束时去重提交 |
| Q07 | US2 | `GET /agents/{a}/policy` | 可选 `standardVersion, draftId, at` | `revision, policy, drafts, activeVersion, versions, selectedStandard`。按生效时间回查标准，可展开草稿来源、风险策略、业务结果映射与阶段默认条件 |
| Q08 | US2 | `PUT /agents/{a}/policy` | `expectedRevision, sections`，按整段提交有改动的配置 | 返回合并后的 `revision, policy, effectiveAt`。缺席的配置段沿用旧值。验证已审核标准的评测项 ID、工具读写性质和版本，冲突时重新读取 |
| Q09 | US2 | `POST /agents/{a}/standards/drafts` | `sourceRefs, baseVersion, generationMode` | 202，`draftId, status`。服务端按人设、工作流、知识、工具、SOP 生成草稿。通过 Q07 查进度、错误和来源 |
| Q10 | US2 | `PUT /agents/{a}/standards/drafts/{draftId}` | `expectedRevision, items, sourceRefs` | 返回 `draftId, revision, validation`。可增删改评测项，已发布内容从指定版本另起草稿 |
| Q11 | US2 | `POST /agents/{a}/standards/drafts/{draftId}/decisions` | `expectedRevision, decision, reason, effectiveAt` | `decision, standardVersion, effectiveAt`。通过后产生不可变标准版本，驳回保留意见。校验同作用域的生效区间和关联规则 |
| Q12 | US2 | `GET /inspections` | `agentId, sessionKey, runId, itemId, reason, status, severity, from, to` | 会话级问题列表、抽样原因、风险标签、适用标准与评测状态。全量规则、风险及随机样本可复核各自分母 |
| Q13 | US2 | `GET /inspections/{inspectionId}` | 可选 `findingId, cursor` | `sessionId, runIds, findings, evidence, standardVersions, actionRecords, outcomes, repairIds`。定位首错轮次、节点、连线和调用，逐项解释证据不足 |
| Q14 | US2 | `POST /inspections/{inspectionId}/reviews` | `expectedRevision, findingId, decision, reason, evidenceRefs` | 返回 `reviewId, effectiveFinding, revision`。复核可确认、驳回或补证，保留原判定和后续动作去重依据 |

Q07 返回 `riskConditionVersion=2` 时支持模型判断叠加关键词和次数。模型须判定失败且给出证据。配置的关键词按本轮提问与最终答复合计非重叠命中次数，默认至少一次。关键词、次数和可选字段比较须同时满足。模型的评判说明不计入次数。仅指标规则支持时间窗口，此时 `minCount` 指 B 组有效样本数。无法执行的模型条件在保存时拒绝，已有歧义条件只转人工复核。

`sections` 中 `inspection` 提供静默时长、随机抽样比例与风险信号。`riskRules` 每项关联 `itemId, evidenceType, condition, action`，动作取 `alert / review / rollback`。US3 增加 `outcomeMappings`，US4 增加 `repairMode`，US5 增加 `replayTargets`，US6 增加 `gates`，US8 增加 `stageDefaults`。设定分段读取和原子保存，让一处编辑能保留其他段。Q10 对每个标准项保留稳定的 `itemId`、适用条件、核验依据、判断方式及来源。Q11、Q21 和 Q36 的 `decision` 取 `approve / reject`。

历史巡检按各轮事发时的有效标准评分，找不到对应版本时显示缺证。逐轮保存规则命中，满足已启用的处置条件即可执行。大模型在会话结束后对风险会话和其余随机入选会话各执行一次整场深检。超时任务以最后一次实际活动及轮次状态核验，待人工、排队中、断点暂停或运行中的轮次先等待。Q06 与定时任务共享结束判定并发锁。重新收到同一结束事件只补证据。

### US3　业务结果核验 · QualityOutcomeApi

| 编号 | 故事 | 方法与路径 | 主要输入 | 返回与约束 |
| --- | --- | --- | --- | --- |
| Q15 | US3 | `POST /agents/{a}/outcome-events` | `eventId, actionType, operationId, occurredAt, sourceVersion, payload` | 202，`outcomeId, accepted, duplicate, status`。校验来源与字段映射。找不到原操作时记录待关联事件，禁止凭订单号猜测 |
| Q16 | US3 | `POST /outcomes/{outcomeId}/queries` | `expectedRevision, reason` | 202，`outcomeId, queryId, status`。只允许按已审核只读接口补查待确认项。程序调度与手动补查共用活动任务锁 |
| Q17 | US3 | `GET /outcomes` | `agentId`，可选 `outcomeId, runId, actionType, status, from, to` | `items, nextCursor`。按 `outcomeId` 展开三路证据、终态依据、时序、待补查时间、原请求与实验归属 |

**结果映射提案**　Q08 的 `outcomeMappings[]` 记录 `actionType, operationIdPath, statusPath, statusMap, eventTimePath, allowedSources, sourcePriority, queryApiId, queryApiRevision, queryInputMapping, intervalSec, deadlineSec`。补查使用服务端登记且经过核验的只读能力，复用既有 API 凭据引用和地址限制。回调方只能提交已授权来源的业务事件。回执传入的目标地址、密钥、Agent 归属和实验组别均不能改变已记录配置。

节点响应、Q15 和 Q16 按业务作用域、动作及操作号汇合。源事件已存在且内容一致时只返回已有结果，内容冲突时返回 409。状态为 `pending / succeeded / failed / unknown / conflict`。以业务生效时间和来源版本判序，终态停止轮询，较早的处理中回执只入历史。矛盾终态缺少可信顺序时保留证据并提交复核。到期转未知，迟到证据可订正原请求绑定的结果和相关统计。保留审批时快照与当时答复的准确性判断。

### US4　归因、方案审核和候选构建 · QualityRepairApi

| 编号 | 故事 | 方法与路径 | 主要输入 | 返回与约束 |
| --- | --- | --- | --- | --- |
| Q18 | US4 | `POST /agents/{a}/repairs` | `findingIds, baseReleaseId, evidenceRefs` 或 `dependencySelection` | 202，`repairId, repairMode, policyRevision, status`。自动归因与人工建单复用同一服务。独立升级时指定目标资源与版本 |
| Q19 | US4 | `GET /repairs` | `agentId, inspectionId, status, repairMode, from, to` | 任务、归因摘要、原模式、确认情况、候选和最近回归批次 |
| Q20 | US4 | `GET /repairs/{repairId}` | 可选 `attempt` | `rootCause, evidenceRefs, sourceRefs, proposal, proposalDigest, status, revision, candidateId, batchIds, attempts` |
| Q21 | US4 | `POST /repairs/{repairId}/decisions` | `expectedRevision, proposalDigest, decision, reason` | 返回 `repairId, revision, status`。通过只允许构建本方案并跑测。拒绝时保留审核证据，变化后的方案须重新核对确认范围 |
| Q22 | US4 | `POST /repairs/{repairId}/retries` | `expectedRevision, failedStep, reason` | 202，返回原 `repairId` 和新 `attempt`。从失败步骤恢复，沿用创建时模式和已批准的内容范围 |
| Q23 | US4 | `GET /candidates/{candidateId}` | 可选 `sourceRef` | `baseReleaseId, releaseId, manifestDigest, changes, dependencies, availableUpgrades, knowledgeChangeId, validation, batchIds`。列出依赖差异和可核实的编辑定位 |

`repairMode=auto` 自动构建与跑测，`confirm` 先生成方案等待人工确认。任务创建时保存模式，排队、恢复和重试均读取任务快照。候选变更提供 `objectKind, resourceId, sourceRevision, nodePath, edgeId, fieldPath, beforeRef, afterRef, evidenceRefs`。`objectKind` 覆盖人设、Prompt、意图边、规则边、知识、图结构、API、MCP 和 Python。来源修订冲突返回 `SOURCE_CHANGED` 并展示差异。候选隔离构建。知识内容采用待发布变更，Agent 发布清单仅引用共享库 ID 和召回配置。

### US5　控制变量回归 · QualityReplayApi

| 编号 | 故事 | 方法与路径 | 主要输入 | 返回与约束 |
| --- | --- | --- | --- | --- |
| Q24 | US5 | `POST /agents/{a}/replays` | `candidateId, baselineReleaseId, targetStandardVersion, cases, selectedNodes`，知识回归附 `impactId` | 202，`batchId, status, acceptedCount, gaps`。自动跑测与桌面手选调用同一入口，服务端固化测试范围 |
| Q25 | US5 | `GET /replays` | `agentId, candidateId, status, from, to` | 返回批次、目标标准、基线、候选摘要、完成度和准入结果 |
| Q26 | US5 | `GET /replays/{batchId}` | 可选 `itemId, status, cursor` | `status, targetStandardVersion, cases, summary, gateId, gaps, nextCursor`。汇总基线与候选的各项差异、模拟证据和无法验证数 |
| Q27 | US5 | `GET /replays/{batchId}/cases/{caseId}` | 可选 `callId, cursor` | `originalRunId, baseline, candidate, decisions, scores, evidenceRefs`。按调用标识展示两侧入参 MD5、结果来源和差异原因 |
| Q28 | US5 | `POST /replays/{batchId}/cancel` | `expectedRevision, reason` | 返回 `batchId, status, revision`。停止后续派发，保留在途调用的最终记录。已取消的批次不得用于提审 |

Q24、Q26 的 `targetStandardVersion` 对应 `Batch.standardVersion`。`cases[]` 通过 `runId` 或服务端样例引用选择样本。`selectedNodes[]` 包含 `workflowId, nodePath` 及必要的子流程实例定位。基线、候选用同批样本和同一目标标准分别评分。逐次比对历史来源、环境、Agent、请求、节点路径、分支、目标、轮次、重试与最终采用的调用。规范化实际入参后计算 MD5，排除独立注入的鉴权材料，保留类型和数组顺序，稳定排列对象键。该摘要仅用于复用判定。

**当前边界**　[批次创建](../../../src/main/java/local/modelui/QualityReplay.java)按提交数组检查手工单批 1–1,000 条，批内去重后返回实际受理数。共享知识自动影响回归按每段 100 对保留完整分母。单页最多 100 条的查询限制与单批受理限制分别计算。选中整模型节点时，节点内的模型和工具调用均视为选中。只改提示词且未选中该节点时，工具按各自入参独立判断。

| 判定顺序 | 下游得到的结果 | Q27 证据 |
| --- | --- | --- |
| 主动选中该节点 | 重新执行本次配置，每次工具调用仍受回放隔离限制 | `reason=selected` |
| 未选中，匹配同一历史调用，入参 MD5 一致且有可用返回 | 只复用原返回并保留新上下文，即使上一步模拟写入同一对象 | `resultSource=history`、`reason=matched`、`historicalCallId` |
| 未选中但入参改变，或历史没有可用结果 | 在当前路径执行，然后逐次判断下游 | `reason=changed / missing`，记录实际来源 |
| 上述需执行操作涉及写入或读写性质未知 | 使用隔离服务。无可用隔离服务时由大模型模拟响应并继续目标流程。模拟失败标明缺证或失败 | `resultSource=sandbox / simulated`，保留模拟依据、参数、工具返回及影响的评测项 |

`replayTargets[]` 指定资源、版本、读写性质与隔离目标引用。普通重执行标为 `executed`。所有回放任务使用独立执行上下文，禁止绑定生产写凭据或以回放结果写线上业务台账。模拟写成功只用于核验决策、参数和返回处理。后续未选的相同查询即使返回历史的 0 张券，仍按历史结果执行。主动选择查券节点则强制重跑。

### US6　知识影响与首次提审 · QualityGateApi

| 编号 | 故事 | 方法与路径 | 主要输入 | 返回与约束 |
| --- | --- | --- | --- | --- |
| Q29 | US6 | `GET /knowledge-changes/{knowledgeChangeId}/impact` | 可选 `agentId, cursor`，只过滤展示 | `impactId, impactDigest, references, affectedCases, missingEvidence, results`。按直接与间接引用方展示检索条件和批次 |
| Q30 | US6 | `POST /knowledge-changes/{knowledgeChangeId}/publish` | `expectedRevision, impactId, impactDigest, batchIds, reason` | 返回 `publishedAt, affectedAgents, changedItems`。重新核对变更、全体引用方和对应回归，缺少报告或摘要过期时返回 409 |
| Q31 | US6 | `GET /gates/{gateId}` | 可选 `itemId` | `gateId, batchId, reportDigest, decision, checks, changeCoverage, blockingCases`。仅完成的有效批次可用于 Q32、Q35 的首次提审 |

候选构建后自动计算知识影响并保存快照，Q29 读取同一变更和引用范围的回归快照，关联全部直接与间接使用者。各引用方强制重跑受影响的知识检索并记录命中、相近问题、标签边界与零命中样本。Q30 单次提交后所有引用方共同读取更新后的知识内容。待发布内容与发布证据分开保存。单个 Agent 恢复稳定版本时继续访问当前已发布知识。

Q08 的 `gates[]` 按 `itemId` 选择必过、阈值或仅观察，可同时限制最低通过率和最低验证覆盖率。Q31 对适用样本分别计算通过数、失败数与无法验证数。已验证通过率为通过数除以通过与失败之和，验证覆盖率为可验证数除以适用数。分母为零返回 `null` 和原因，必需证据缺失时阻止提审。门槛按原始计数判断，展示时才四舍五入。

**变更覆盖建议。** Q24 自动任务把受影响的调用显式加入变量清单，手工任务沿用用户选项。Q31 的 `changeCoverage` 列出已触达的源修订、实际采用的尝试与未执行原因。修改后的函数若仅命中历史复用，依然按原 MD5 规则返回，候选函数的执行证据标为缺失。依赖该证据的必过项须补测，观察项只展示缺口。

### US7　分流、审批与回滚 · QualityExperimentApi

| 编号 | 故事 | 方法与路径 | 主要输入 | 返回与约束 |
| --- | --- | --- | --- | --- |
| Q32 | US7 | `POST /agents/{a}/experiments` | `candidateId, baselineReleaseId, gateId, routingMode, stages, groupMapping` | 201，`experimentId, revision, status, activeBps`。新实验从零候选流量开始，冻结版本与各阶段设置，校验分流字段及统计能力 |
| Q33 | US7 | `GET /experiments` | `agentId, status, from, to` | 返回实验、基线、候选、计划与生效比例、建议、审批和回滚状态 |
| Q34 | US7 | `GET /experiments/{experimentId}` | 可选 `stageId` | `revision, stages, assignmentStats, exposures, approvals, activeBps, effects, rollback, pendingWrites`。同时展示已批准和实际生效时间 |
| Q35 | US7 | `POST /experiments/{experimentId}/approvals` | `expectedRevision, stageId, fromBps, targetBps, reportDigest` | 201，`approvalId, status, revision`。首次核对 Q31，后续核对 Q41。只允许创建下一个阶段的申请 |
| Q36 | US7 | `POST /approvals/{approvalId}/decisions` | `expectedRevision, experimentRevision, decision, reason` | 返回 `approvalId, decision, effectId, status, revision`。人工批准一次调整或驳回，驳回维持当前比例 |
| Q37 | US7 | `POST /experiments/{experimentId}/effects` | `eventId, effectId, stageId, sourceRevision, targetBps, occurredAt` | 返回 `applied, activeBps, reason`。只接受与当前指令、上游和审批范围匹配的回执，过期指令仅供审计 |
| Q38 | US7 | `INTERNAL rollbackExperiment` | `experimentId, candidateId, riskEventId, ruleRevision, evidenceRefs` | 返回 `rollbackId, stableReleaseId, effectiveAt`。真实线上风险规则命中后服务端直接执行，已回滚时复用原记录 |
| Q39 | US7 | `GET /approvals` | `agentId, experimentId, status, cursor` | 返回审批单、当前与目标比例、报告摘要、审核记录及生效状态。此表只列实验变更审批 |
| Q43 | US7 | `POST /experiments/{experimentId}/stop` | `expectedRevision, reason` | 200，返回实验详情。待生效时撤销为 `cancelled`，运行时停止为 `stopped`。候选流量归零，原审批失效，`closure` 记录此前比例、原因、时间和操作者 |
| Q44 | US7 | `POST /experiments/{experimentId}/stages` | `expectedRevision, reason, stages`，建议带 `policyRevision` | 201，返回实验详情及 `planChanges`。仅可在最后一档已生效且无待批申请时追加更高的递增比例。原有阶段保持不变，新增阶段仍按 Q35、Q36 逐档申请和审核 |

- Q34 以 `canStop` 和 `canAppendStages` 提供当前可用操作。[详情中的 exposures](../../../src/main/java/local/modelui/QualityExperiments.java) 当前最多返回最近 200 条，不能用数组长度代表累计曝光。阶段内完整口径见 Q40，分配数、执行数和指标有效样本数各自计数。Q43 使迟到的上游回执失效，已派发的写操作仍需核对实际结果。正式晋升的稳定版不通过此接口撤销。
- `routingMode=user_hash` 由 Model UI 按固定的实验标识、盐和稳定用户 ID 计算确定性分桶，按获批的基点比例分流。在同一实验和同一配置下，换会话或订单仍保持组别。`routingMode=upstream` 直接使用受信来源的 `upstreamGroup={experimentId,groupKey,sourceRevision}` 映射到 A/B，上游调整比例后通过 Q37 回传。分组只接受当前已生效配置。
- 第一次执行前缺少该方式所需的标识时，整场标记 `excluded`，走现网稳定版本，保留原因并继续参加线上巡检。后续补齐标识仍排除该场。明确指定 A 的样本单独计入 A。过期、错实验或无效的上游组别按无有效标识处理。记录真实上游输入与最终执行版本，回滚覆盖所有候选分组。
- Q35 和 Q36 绑定实验、候选、基线、阶段、起止比例、规则修订和报告摘要。批准与实际切流各自比对当前修订。百分之百生效后原子登记新稳定版本和可回退基线。候选内容变化或回归报告失效须重新核对准入。工作流人工节点、修复方案、实际放量三类审批只在各自作用域内生效。
- Q38 抢先使该实验的旧审批与在途切流指令失效，本地候选流量立即归零。新会话和已有会话的下一轮均走稳定版，即使上游仍传 B。派发、重试和旧候选审批恢复前再次核验停流状态。已发出的写入按业务操作号核查，结果未知时禁止重发。Q37 的迟到生效回执不能恢复候选。恢复流量重新申请人工批准。
- 停流后保留每一轮实际曝光和业务结果。重放、调试、模拟证据和其他实验的迟到风险不会触发当前实验的回滚。旧报告可以补记证据，原审批快照仍可直接查阅。

### US8　阶段评估 · QualityStageApi

| 编号 | 故事 | 方法与路径 | 主要输入 | 返回与约束 |
| --- | --- | --- | --- | --- |
| Q40 | US8 | `GET /experiments/{experimentId}/stages/{stageId}/metrics` | 可选 `metricId, from, to` | `asOf, actualGroups, excludedCount, sampleUnit, metrics, pending, unknown, coverage`。时间筛选只影响显示，审批绑定完整阶段统计 |
| Q41 | US8 | `GET /experiments/{experimentId}/stages/{stageId}/recommendation` | 当前生效阶段 | `reportDigest, ruleRevision, decision, checks, missingSamples, remainingSec, nextStageId`。只读呈现建议与原因，审批由 Q35–Q36 独立执行 |
| Q42 | US8 | `POST /agents/{a}/stage-checks` | `routingMode, stages, policyRevision, upstreamCapabilities` | 200，`effectiveStages, errors, warnings`。创建前预览各阶段实际条件与可计算性，保存时 Q32 再次核验 |

`stageDefaults[]` 与 `stages[].metrics[]` 配置 `metricId, direction, sampleUnit, absoluteLimit, minImprovementBps, maxRegressionBps, minSamplesPerArm, minObservationSec`。按阶段覆盖默认值。相对改善按 A 组基准计算，比例指标退化上限按百分点折算为基点。计时等非比例指标改用 `maxRegressionValue`，单位与指标一致。A 组为零时相对改善不可计算，只有预先配置的替代条件可以接管。只提供组标识时按实际获得的去重依据显示有效样本量。若选择独立用户为单位却缺少去重依据，Q42 返回字段错误。

只有实际生效后才开始计时。统计以归属正确、已获得证据的线上曝光为基础，保留待确认、无法验证和未入组数量。资料不足为 `observe`，已具备证据但条件未达标为 `hold`，全部启用条件达标才为 `recommend`。未达标的建议与触发紧急回滚分别判定。每次新增流量，包括全量，都走 Q35–Q36。

## 请求和响应示例

以下均为合成数据，省略凭据与通用头。Q02 使用上游已分组的输入，实际发布版本由服务端解析。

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

Q27 里一条未选中节点的调用判定示例。实际 MD5 应由服务端计算，下列为示例字符串。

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
  "reportDigest": "sha256:2d0467bf954f49ef499c85a61bd7d227374fdaeeb77b799715970fbb4e8b8a23"
}
```

若实验已自动回滚，旧审批决策 Q36 返回 HTTP 409。

```json
{
  "error": {
    "code": "APPROVAL_STALE",
    "message": "实验已回滚。请查看当前稳定版本和回滚记录。",
    "currentRevision": 9,
    "retryable": false
  }
}
```

## 失败、并发与恢复

沿用 `{"error":{"code":"…","message":"…","path":"…"}}`，按需附 `currentRevision, nodeId, edgeId, blockingItems, retryable`。客户端从资源详情重新读取生效状态。只有可恢复错误才按原幂等键重送。

| HTTP | 典型代码 | 调用方处理 |
| --- | --- | --- |
| 400 / 413 / 415 | `INVALID_REQUEST`、`CURSOR_INVALID`、`LIMIT_EXCEEDED`、`UNSUPPORTED_MEDIA_TYPE` | 指明错误路径，修正参数或缩小单次提交 |
| 403 / 404 | `ORIGIN_DENIED`、`SOURCE_DENIED`、`RESOURCE_NOT_FOUND` | 核对同源、来源授权与资源归属 |
| 409 | `IDEMPOTENCY_CONFLICT`、`REVISION_CONFLICT`、`SOURCE_CHANGED`、`SESSION_BUSY`、`SESSION_CLOSED` | 读取当前任务或配置，提示修订冲突或已结束。冲突后禁止静默覆盖 |
| 409 | `GATE_BLOCKED`、`IMPACT_CHANGED`、`APPROVAL_STALE`、`EXPERIMENT_STOPPED` | 展示缺少的证据或已失效的审批，回到对应报告 |
| 422 | `MAPPING_INVALID`、`UNSAFE_TARGET`、`METRIC_UNAVAILABLE` | 修复回执字段映射、隔离目标或独立样本配置 |
| 429 / 503 | `QUEUE_FULL`、`STORE_UNAVAILABLE` | 根据 `Retry-After` 或退避策略重试。受理结果不明时先按原键查重 |

## 内部事件与外部平台对接建议

内部事件采用 `eventId, kind, agentId, aggregateId, revision, occurredAt, causationId, payloadRef`。事务提交后消费。按 `eventId` 幂等、按聚合修订校验顺序。消费者重启后读取未完成任务，已完成步骤沿用结果。下表给出拟议的最小衔接方式。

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

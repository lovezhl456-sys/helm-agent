# 开发与验收

[项目说明书](../README.md) · [用户手册](user-guide.md) · [模块架构](architecture.md) · [代码导读](code-map.md) · [部署手册](deployment/README.md) · [安全说明](../../SECURITY.md)

## 从干净检出开始

以下命令默认从 Git 仓库根目录运行。直接执行测试模块时，括号内的命令会先进入 `helm/backend`，退出后保留原工作目录。根据工作内容选择一条路径。检查文档不需要 JDK、Docker 或模型凭据。

### 修改文档、接口或部署脚本

准备 Python 3.12 和 Git。新增的文档和源码要先加入 Git 索引，才能通过严格的文件检查。

~~~sh
python3 -B helm/deploy/check-layout.py --require-tracked
python3 -B -m unittest discover -s helm/deploy/tests
~~~

布局检查会解析相对链接、标题锚点、页面资源与镜像构建输入。页面导航相对 HTML 地址解析，动态脚本导入相对调用方模块，CSS 引用相对样式文件。移动资源时同时核对这三种路径和 [.dockerignore](../../.dockerignore)。文档单测把[质量接口表](../backend/specs/009-agent-quality-loop/contracts/api.md)与控制器逐条比对，校验编号、路径、方法、成功状态码和受信入口，并用 `list` 核对下文的检查 ID。首装测试用 Docker 替身，无法证明容器已经启动。

### 第一次跑后端

使用 JDK 21、Maven 3.9、Python 3.12 和 Git。先用 Maven 构建，允许按需下载依赖。验收脚本日常使用 Maven 的离线模式，空缓存时直接执行 `quick` 会报缺依赖。

~~~sh
mvn -B -ntp -f helm/backend/pom.xml package
python3 -B helm/backend/deploy/module_boundaries.py --jar helm/backend/target/model-ui-service.jar
python3 -B helm/deploy/verify.py quick --built
~~~

`--built` 只复用当前的 `helm/backend/target/model-ui-service.jar`。仅在刚用相同源码构建并且依赖未变时使用。日常修改后运行 `python3 -B helm/deploy/verify.py quick`，它会先离线重建。依赖改变后再执行一次上面的两步。

[模块检查](../backend/deploy/module_boundaries.py)会逐项列出缺少的类和已过期的类。遇到旧包残留时，用干净检出重新构建。先核对 `target/` 里是否还有本地 JDK、Maven 缓存和原生运行时。直接执行 `clean` 会一起删除这些目录。

如需对照 Docker 和本机的 JAR 摘要，先统一依赖和工具链，再用 `TZ=UTC MAVEN_OPTS="-Duser.timezone=UTC $MAVEN_OPTS" mvn -B -ntp -f helm/backend/pom.xml package` 构建。压缩包的时间字段也会影响整个文件的摘要。

快速检查在一个隔离服务中核对审批与派发、API 结果和会话变量、指标分母、冲突评分、无效证据五类行为。结果写入 `helm/backend/target/verify/latest.md` 和同目录的 `latest.json`。下一次执行会覆盖摘要，请勿在同一检出中并发运行两个验收命令。

## 按改动选测试

`list` 列出 R01–R17 的案例，`list --job` 列出指定作业的检查 ID、源文件与额外依赖。两者都不会启动服务。

~~~sh
python3 -B helm/deploy/verify.py list
python3 -B helm/deploy/verify.py list --job quality
~~~

| 改动 | 从仓库根目录执行 | 重点验证 |
| --- | --- | --- |
| 审批与恢复 | `python3 -B helm/deploy/verify.py quick --case R01` | 继续或重试不会重复派发 |
| 模型接入 | `python3 -B helm/deploy/verify.py full --check ci.implementation.model_settings --check ci.implementation.tool_call_compat` | 配置读回、协议与工具回执 |
| 分流和回放 | `python3 -B helm/deploy/verify.py full --check ci.quality.us7 --check ci.quality.responses_replay` | 分组稳定性、实际曝光、同轮多次调用的顺序 |
| 请求日志 | `python3 -B helm/deploy/verify.py full --check ci.phase1.phase1_trace` | 返回列表后焦点和滚动位置，需浏览器 |
| 售后订单 | `python3 -B helm/deploy/verify.py full --check ci.phase1.quality_aftercare_matrix` | 查单次数、回调和重试，需 Docker 和 MySQL 镜像 |
| 桌面操作 | `python3 -B helm/deploy/verify.py full --job product` | Agent 编辑、画布与资源管理，需浏览器及临时库 |
| 版本管理 | `python3 -B helm/deploy/verify.py full --job versions` | 草稿、恢复、审批，需浏览器及临时库 |

`full` 不带筛选会尝试全部作业，其中包含平台专用检查。GitHub Actions 分别在 Linux 与 macOS 运行。若在单机上缺少某个运行时，报告会列出未验证的范围。

### 失败后怎么处理

| 现象 | 下一步 |
| --- | --- |
| 退出码 0 | 所选检查通过，或没有待重跑项。核对报告里的检查 ID 与范围 |
| 退出码 1 | 有检查失败。按报告中的脚本和提示定位，修复后执行 `python3 -B helm/deploy/verify.py failed` |
| 退出码 2 | 先看命令行参数和报告。缺依赖、平台不适用或中断时，补齐条件后重新执行原命令 |

`failed` 只重跑上次报告中状态为 `failed` 的检查。它保留其余未完成项，不会自动补跑 `missing`、`unsupported` 或 `pending`。如果服务包在验收期间被其他构建替换，请用同一份源码和服务包从头重跑相关检查。

## 直接运行单个测试模块

常规回归优先使用上表中的检查 ID。排查单个失败时，可按[测试目录](../backend/tests/)中的实际模块名运行。Python 的 `-m` 从后端目录发现 `tests` 包，并保留公共测试支持代码的导入关系。这样运行输出写到当前终端，不更新 `verify.py` 的验收摘要。

| 目录 | 用途 |
| --- | --- |
| [suites](../backend/tests/suites/) | 按业务组织的接口、运行与集成用例 |
| [support](../backend/tests/support/) | 启动隔离服务、构造会话、编排评测和模拟外部系统。公共操作在这里维护 |
| [browser](../backend/tests/browser/) | 无头桌面操作。由对应的 Python 用例启动，使用该用例的动态回环地址 |
| [fixtures](../backend/tests/fixtures/) | 合成的请求、回执和预期结果。资源路径统一见 [paths.py](../backend/tests/paths.py) |

例如，已按本文构建服务包后，可以在仓库根目录执行以下命令，核对写事务回滚与事件通知，再核对实验分配与实际曝光。

~~~sh
(cd helm/backend && python3 -B -m tests.suites.execution.transaction_events)
(cd helm/backend && python3 -B -m tests.quality_acceptance --suite us7)
~~~

保留原有的直接命令 `python3 -B helm/backend/tests/quality_acceptance.py --suite partner_contract`。这是一个不连接外部平台的静态契约用例。质量回归编号通过[聚合入口](../backend/tests/quality_acceptance.py)映射到业务模块。例如 `us7` 对应[实验回归](../backend/tests/suites/quality/experiments.py)。如果只改了公共辅助函数，应找出其调用方再选择受影响的测试组。

## 扩展检查

根据所选作业准备本机 Docker、MySQL 8.4 临时镜像、Node.js、Playwright、Chromium、OpenSSL、本地 BGE 和原生 Python 函数运行时。请使用独立测试环境。浏览器以无头模式运行，第一次安装依赖和下载模型权重需要网络访问。

~~~sh
docker pull mysql:8.4
browser_root="$(mktemp -d)"
npm install --prefix "$browser_root" --no-save --no-audit --no-fund --ignore-scripts playwright@1.56.1
"$browser_root/node_modules/.bin/playwright" install chromium
export NODE_PATH="$browser_root/node_modules"
python3 -B helm/backend/deploy/knowledge-runtime.py
~~~

无头 Linux 环境还需要 Chromium 系统依赖和中文字体。macOS 上构建本机 Jep 运行时还需要 C 编译器和 uv。使用独立终端设置好 JAVA_HOME 后执行以下命令。

~~~sh
uv python install 3.12.13
sh helm/backend/deploy/function-runtime.sh
~~~

已构建后端且浏览器环境就绪时，可单独验证售后请求、节点、回归和版本采用。

~~~sh
(cd helm/backend && python3 -B -m tests.suites.desktop.browser_execution_journey --check)
~~~

验证时使用临时数据库与本地可控应答，分别覆盖正常和降级请求。自动化不会给出在线模型的真实答复质量。涉及外部平台的样例只做本地接口契约核对。不要把真实凭据交给测试程序。

## 持续集成

[GitHub Actions 配置](../../.github/workflows/helm-ci.yml)先检查公开输入、接口文档、构建清单和首装流程，再把测试拆为以下作业。推送、拉取请求及手动触发均可运行。镜像联测在推送到 `main`、推送标签或手动触发时运行，普通分支和拉取请求不构建镜像。

| 作业 | 重点 |
| --- | --- |
| implementation | 静态引用、服务契约、写事务与事件、模型配置隔离、团队权限、资源目录、XLSX 导入 |
| quality | 评测、修复、回归和风险策略 |
| mysql | 独立数据库中的契约、容量、成员权限、质量路径与 XLSX 导入 |
| phase1 | 审批、会话顺序、证据保留、售后重试、工作表原行号与本地语义检索 |
| versions | 草稿、候选、恢复、审批与版本界面 |
| product | 桌面操作、焦点、画布、权限和慢请求 |
| native | macOS 下的 Jep 函数运行与联合测试 |
| images | 核对前后端镜像提交、构建输入、组件两个地址的摘要、容器运行时和独立 MySQL 交接与重建 |

[知识库 XLSX 回归](../backend/tests/suites/knowledge/knowledge_sheet_import.py)在两种临时库上分别运行。覆盖无缓存、过期缓存、有正确缓存的公式以及表头、共享公式、空行，检查拒绝后重启读回和纯值重试。桌面表单另测首次上传错误后重新选择文件。可单独运行以下命令，第二条需 Docker 和 MySQL 8.4 镜像。

~~~sh
(cd helm/backend && python3 -B -m tests.suites.knowledge.knowledge_sheet_import)
(cd helm/backend && python3 -B -m tests.suites.knowledge.knowledge_sheet_import --mysql)
~~~

[切换编排测试](../deploy/tests/test_switch.py)用替身核对主入口、额外入口及受保护实验，覆盖停机前阻断、切换失败和回退失败。[网关跨版本测试](../backend/tests/suites/deploy/gateway_compat.py)在随机回环端口启动独立 Nginx，读取本仓历史提交 `9fa1705` 与 `8cfaeb7` 的网关配置和脚本，与当前版本双向配对。测试结束后关闭临时服务。公开输入作业在每次推送或 PR 时运行这两组检查。本地复现需要完整 Git 历史和 PATH 中可用的 nginx。

~~~sh
python3 -B -m unittest discover -s helm/deploy/tests -p test_switch.py
(cd helm/backend && python3 -B -m tests.suites.deploy.gateway_compat)
~~~

镜像检查会构建测试镜像并启动独立组件，不发布到镜像仓库。查看作业结果时同时核对实际执行范围和跳过项。若需要验证旧版升级，请单独使用可信、兼容的历史服务包。下列入口只适用于尚未引入 API 输出命名空间的旧版，仓库不附带旧包。

~~~sh
(cd helm/backend && python3 -B -m tests.suites.operations.phase1_upgrade --mysql --baseline /path/to/legacy-service.jar)
~~~

## 工具调用兼容与模型配置

在已构建 JAR 的仓库中，运行 `python3 -B helm/deploy/verify.py full --job implementation --built`。该作业包括模型配置、回环协议、权限、取消和运行恢复。桌面交互单独执行 `(cd helm/backend && python3 -B -m tests.suites.integrations.model_settings --browser)`，需要已有的 Playwright 与 Chromium。均不需要真实模型凭据。

单独运行 `python3 -B helm/deploy/verify.py full --check ci.implementation.tool_call_compat --built` 可从独立工作流入口检查旧配置、显式兼容模式和严格模式。测试用本机模型替身和回显 MCP 核对实际收到的请求，覆盖不同协议间切换、首轮阻断、主备都被阻断、取消、配置变化及工具发出后不重发。事件 `model.continued` 的 `guardFallback` 表示切换备用模型，`toolRecheck` 表示兼容模式的候选复核。核对首轮请求、末次回执、两侧资源验证记录，并确保被阻断的参数未进入下一次请求或运行输出。

该入口还会自动执行[工具执行要求回归](../backend/tests/suites/integrations/tool_policy_cases.py)。它将模型请求、MCP 实收、模拟出票台账、最终答复和重提同一幂等键后的结果分别断言。测试环境只使用回环服务。

运行 [工具派发测试](../backend/tests/suites/integrations/tool_execution.py) 时，默认使用独立 SQLite 库。下面的命令从仓库根目录执行。加 `--mysql` 会使用 Docker 新建临时 MySQL 8.4，结束后释放。CI 的 `implementation` 和 `mysql` 作业分别执行两种数据库的同组断言。

~~~sh
(cd helm/backend && python3 -B -m tests.suites.integrations.tool_execution)
(cd helm/backend && python3 -B -m tests.suites.integrations.tool_execution --mysql)
~~~

可追加 `--suite rules`、`--suite operations` 或 `--suite answers` 定位单组失败。

| 套件 | 必须核对的结果 |
|---|---|
| [rules](../backend/tests/suites/integrations/tool_dispatch/rules.py) | 发送给主备模型的工具都在授权范围内。参数来源不符、重复对象和遗漏对象要整批拒绝。额外切换条件只在首轮且派发前有效。纯文字讲解须显式开启 |
| [operations](../backend/tests/suites/integrations/tool_dispatch/operations.py) | 同键异参、并发、运行过期和进程重启都不能重复写入。取消后释放占用，已发出的请求只做同键只读查证。错号、重复字段和无效状态不能当成成功 |
| [answers](../backend/tests/suites/integrations/tool_dispatch/answers.py) | 经过断点、子图和 Agent 模板后仍只返回可信值。下一轮不继承上轮的锁。核对已发布版本、自动及手动回放的真实写入次数 |

桌面回归在 `product` 作业通过 `(cd helm/backend && python3 -B -m tests.suites.integrations.model_settings --browser)` 执行。分别在笔记本和大屏、浅色和深色下用鼠标和键盘编辑规则，重开画布并执行。除配置读回外，还核对模型请求、工具实收、最终回执、故障查证和重复提交。

| 入口 | 重点检查 |
|---|---|
| [Agent 会话](../backend/tests/suites/agents/agent_tool_policy.py)，随[画布选边测试](../backend/tests/suites/agents/agent_canvas_routes.py)运行 | 公共模板意图和答复、子流程新建与升级、备用模型只切一次、兼容复核、派发后不重试、回执错误不进入下一步 |
| [来源版本](../backend/tests/suites/agents/agent_sources.py) | 模拟旧版遗漏配置的主图。只读和取消不写入，确认补入后来源修订与用户布局不变 |
| [质量发布与候选](../backend/tests/suites/quality/provenance/quality_tool_policy.py)，随[工具证据测试](../backend/tests/suites/quality/provenance/quality_tool_evidence.py)运行 | 变更或清除工具策略后，保留未变的主模型，按新策略重跑模型。无权访问任一主备模型时不能读取对应记录或引入新依赖 |
| [质量回放](../backend/tests/suites/quality/provenance/quality_guard_replay.py)，随[工具证据测试](../backend/tests/suites/quality/provenance/quality_tool_evidence.py)和 [MySQL](../backend/tests/suites/mysql/mysql_quality.py) 的 `tool_guard` 组运行 | 自动模式选中「参数错误」时，已发布 Agent、基线和候选均须在派发前切换。已拦截的正文和错误回执不能写进新决策。未授权回放的原工具只收到原始业务请求 |

用 `python3 -B helm/deploy/verify.py full --check ci.quality.tool_evidence --built` 单独执行上述质量回归。按[工作流操作说明](user-guide.md#要求实际调用或按工具回执核对答复)手动验收时，至少检查以下几类相反结果。

| 场景 | 通过条件 |
|---|---|
| 自动或必须调用 | 可以追问时允许直接返回。明确要求调用时直接答复报 `MCP_CALL_REQUIRED` |
| 授权与输入定义 | 未绑定的工具、组合约束不符、重复槽位和疑似嵌套参数都不派发。远程引用等不支持的约束报 `MCP_SCHEMA_UNSUPPORTED`，不向上游发请求 |
| 固定数量 | 少一笔、多一笔和第二批均报 `MCP_CALL_LIMIT`。检查被拒绝的整批未到达工具服务。正确批次保留每笔调用与回执编号 |
| 实际业务状态 | 正常响应但业务拒绝时报 `MCP_RECEIPT_INVALID`。状态正确但答复多了其他文字时报 `MCP_RECEIPT_MISMATCH`，错误答复不写入节点输出 |
| 失败与切换 | 握手失败与出票后返回 HTTP 503 的对照分别检查未派发和执行结果待核对。工具写入后失败保留已发生的操作记录，不自动补发。备用模型也必须遵守同一执行要求。不能用固定结束语代替成功结果 |

[工具兼容组件](../backend/src/main/java/dev/toolcall/compat/ToolCallStream.java)以独立仓库的固定源码快照纳入构建。锁文件记录 Maven 坐标与逐文件摘要，正式构建不依赖未发布的自定义制品或相邻目录。不要在快照里另改一份解析逻辑。

- 核对快照执行 `python3 -B helm/deploy/toolcall-source.py`。
- 升级时先在独立仓库 `tool-call-compat` 运行 `mvn verify` 和 `python3 scripts/check_regression.py --all`，再回到 Helm 仓执行 `python3 -B helm/deploy/toolcall-source.py --sync /path/to/tool-call-compat`。核对差异、锁文件和镜像白名单，再构建项目执行回归。
- [Helm 模型适配器](../backend/src/main/java/local/modelui/integration/model/ModelToolAdapter.java)负责选择协议与错误映射。[MCP 执行器](../backend/src/main/java/local/modelui/integration/model/McpExecution.java)在任何业务请求派发前校验整批调用。没有必要用真实写操作来测试恢复逻辑。

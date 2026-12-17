# 开发与验收

[项目说明书](../README.md) · [用户手册](user-guide.md) · [部署手册](deployment/README.md) · [安全说明](../../SECURITY.md)

## 最短路径

在 Git 仓库根目录准备 Python 3.12、JDK 21、Maven 3.9。确认终端能运行 java、mvn 和 python3，构建期间允许访问 Maven 仓库。

~~~sh
python3 -B helm/deploy/verify.py list
python3 -B helm/deploy/verify.py quick
~~~

快速检查在一个隔离服务里验证审批与派发、API 结果和会话变量、指标分母、冲突评分、无效证据五类行为。执行结果保存在 helm/backend/target/verify/latest.md 和同目录的 latest.json。下一次执行会覆盖摘要。要对照两次结果，请先将上一次报告留在仓库外。

| 目标 | 命令 |
| --- | --- |
| 只测指定的操作 | python3 -B helm/deploy/verify.py quick --case R01 |
| 运行售后订单矩阵 | python3 -B helm/deploy/verify.py full --check ci.phase1.quality_aftercare_matrix |
| 验证桌面编排与资源管理 | python3 -B helm/deploy/verify.py full --job product |
| 版本管理 | python3 -B helm/deploy/verify.py full --job versions |
| 完整回归 | python3 -B helm/deploy/verify.py full |
| 重跑上次未通过或未执行的项目 | python3 -B helm/deploy/verify.py failed |

退出码 0 表示本次选择的检查通过，或没有待重跑的检查。1 表示存在失败。2 表示缺依赖、平台不适用、检查未完成或参数错误。请同时核对命令选择的范围。只在刚刚用相同源码构建、依赖未变时使用 --built。

## 扩展检查

以下命令按需执行。完整回归还要准备 Docker、MySQL 8.4 临时镜像、Node.js、Playwright、Chromium、OpenSSL、本地 BGE 和原生 Python 函数运行时。请使用独立测试环境。浏览器以无头模式运行，第一次安装依赖和下载模型权重需要网络访问。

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
cd helm/backend
python3 -B tests/browser_execution_journey.py --check
~~~

验证时使用临时数据库与本地可控应答，分别覆盖正常和降级请求。自动化不会给出在线模型的真实答复质量。涉及外部平台的样例只做本地接口契约核对。不要把真实凭据交给测试程序。

## 持续集成

[GitHub Actions 配置](../../.github/workflows/helm-ci.yml)先检查公开输入、构建清单和新装流程，再把测试拆为以下作业。推送、拉取请求及手动触发均可运行。镜像联测另由手动执行或标签触发。

| 作业 | 重点 |
| --- | --- |
| implementation | 静态引用、服务契约、模型配置隔离、团队权限、资源目录 |
| quality | 评测、修复、回归和风险策略 |
| mysql | 独立数据库中的契约、容量、成员权限与质量路径 |
| phase1 | 审批、会话顺序、证据保留、售后重试与资源检索 |
| versions | 草稿、候选、恢复、审批与版本界面 |
| product | 桌面操作、焦点、画布、权限和慢请求 |
| native | macOS 下的 Jep 函数运行与联合测试 |

镜像检查会构建测试镜像并启动独立组件，不发布到镜像仓库。查看作业结果时同时核对实际执行范围和跳过项。若需要验证旧版升级，请单独使用可信、兼容的历史服务包。下列入口只适用于尚未引入 API 输出命名空间的旧版，仓库不附带旧包。

~~~sh
python3 -B helm/backend/tests/phase1_upgrade.py --mysql --baseline /path/to/legacy-service.jar
~~~

## 工具调用兼容与模型配置

在已构建 JAR 的仓库中，运行 `python3 -B helm/deploy/verify.py full --job implementation --built`。该作业包括模型配置、回环协议、权限、取消和运行恢复。桌面交互单独执行 `python3 -B helm/backend/tests/model_settings.py --browser`，需要已有的 Playwright 与 Chromium。均不需要真实模型凭据。

[工具兼容组件](../backend/src/main/java/dev/toolcall/compat/ToolCallStream.java)以独立仓库的固定源码快照纳入构建。锁文件记录 Maven 坐标与逐文件摘要，正式构建不依赖未发布的自定义制品或相邻目录。不要在快照里另改一份解析逻辑。

- 核对快照执行 `python3 -B helm/deploy/toolcall-source.py`。
- 升级时先在独立仓库 `tool-call-compat` 运行 `mvn test`，再回到 Helm 仓执行 `python3 -B helm/deploy/toolcall-source.py --sync /path/to/tool-call-compat`。核对差异、锁文件和镜像白名单，再构建项目执行回归。
- [Helm 模型适配器](../backend/src/main/java/local/modelui/ModelToolAdapter.java)负责选择协议与错误映射。[MCP 执行器](../backend/src/main/java/local/modelui/McpExecution.java)在任何业务请求派发前校验整批调用。没有必要用真实写操作来测试恢复逻辑。

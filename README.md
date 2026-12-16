# Helm Agent

面向客服团队的桌面工作台。用画布编排业务流程，把流程、知识库和工具交给 Agent，再从每次对话的执行记录判断答复是否可靠。

[项目说明书](helm/README.md) · [用户手册](helm/docs/user-guide.md) · [Docker 部署](helm/docs/deployment/README.md) · [开发与验收](helm/docs/verification.md) · [安全说明](SECURITY.md)

## 从一笔退款开始

顾客问“订单已付款，退款到账了吗？”查单接口只返回了支付结果。此时，回答“退款已到账”会误导顾客。在 Helm 里，可以从三个地方追查这类问题。

| 你在做什么 | 从哪里入手 | 能看到什么 |
| --- | --- | --- |
| 设计回答路径 | 工作流画布、Agent 配置 | 查单和知识检索如何衔接，哪些条件需要人工复核 |
| 复盘一条答复 | 执行日志 | 本次请求实际经过的节点、命中的连线以及工具返回的证据 |
| 验证修复 | 质量优化、发布管理 | 哪些调用复用历史结果、哪些重新执行、哪个版本实际承接了流量 |

## 快速开始

~~~sh
git clone https://github.com/lovezhl456-sys/helm-agent.git
cd helm-agent
python3 -B helm/deploy/check-layout.py --require-tracked
python3 -B helm/deploy/release.py --sources
~~~

这两项检查只读取源码。要使用桌面界面，按[部署手册](helm/docs/deployment/README.md)构建镜像、生成仓库外的私有配置并初始化空库。示例使用本机端口 18081，默认不开放外部工具和模型访问。

启动后进入**工作流 → 场景模板中心 → 退款申请核验**。用样例订单 A1024 验证人工复核，用 Z9999 验证未命中分支。两次都不需要在线模型密钥，也不会执行真实退款。[逐步操作和预期结果](helm/docs/user-guide.md)

只想先检查后端逻辑时，准备 Python 3.12、JDK 21 和 Maven 3.9，从仓库根目录运行以下命令。首次构建需要下载依赖。

~~~sh
python3 -B helm/deploy/verify.py quick
~~~

## 仓库结构

| 目录 | 内容 |
| --- | --- |
| [helm/frontend](helm/frontend/) | 原生 HTML、CSS 和 JavaScript，包含画布、调试、日志与管理页 |
| [helm/backend](helm/backend/) | Spring Boot 服务、工作流引擎、质量与发布逻辑、函数和知识运行时 |
| [helm/deploy](helm/deploy/) | Docker 构建、Nginx、数据库初始化、发布校验与验收入口 |
| [helm/backend/tests](helm/backend/tests/) | 合成业务数据、隔离服务和无头浏览器回归 |
| [helm/docs](helm/docs/) | 使用、部署与开发文档 |

默认部署面向受信任的本机环境。请勿直接映射到公网。模型、外部工具、真实业务数据和生产配置需要由部署者单独接入。仓库不附带可用的模型密钥、业务数据库或已发布的客服实例。

画布使用的第三方代码、来源和许可见[组件声明](helm/frontend/wire-licenses/NOTICE.txt)。这些许可适用于声明中列出的组件。

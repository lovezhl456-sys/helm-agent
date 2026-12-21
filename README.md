# Helm Agent

Helm 是一个面向客服团队的桌面工作台。用画布编排查单、知识检索和人工复核，把流程交给 Agent，在同一条请求里检查模型拿到了什么证据，再用历史样本验证修复效果。

[项目说明书](helm/README.md) · [用户手册](helm/docs/user-guide.md) · [Docker 部署](helm/docs/deployment/README.md) · [模块架构](helm/docs/architecture.md) · [代码导读](helm/docs/code-map.md) · [开发与验收](helm/docs/verification.md) · [安全说明](SECURITY.md)

[Agent 文档](helm/docs/agent/README.md) · [项目约定](AGENTS.md) · [可直接使用的提示词](helm/docs/agent/prompts.md)

在编程工具中打开项目根目录，使用 DeepSeek Flash 等模型时，先让助手读取 `AGENTS.md`。用两张样例订单理解工作流，或沿请求 ID 查清 Agent 为什么走了这条边。

## 从一次退款咨询开始

顾客问「订单已付款，退款到账了吗？」如果查单接口只返回支付状态，客服还缺少判断退款到账的证据。可以在 Helm 里沿着这条请求解决三个问题。

| 问题 | 去哪里看 | 判断依据 |
| --- | --- | --- |
| 为什么走了这条流程？ | 工作流画布、Agent 主工作流 | 规则边和意图边的顺序、必填参数、兜底去向 |
| 模型为什么这样回答？ | 执行日志 → 请求详情 | 当时的工作流修订、实际路径、查单返回与模型输入 |
| 修改提示词有用吗？ | 质量优化 → 回归测试，发布管理 | 固定同一批样本，对照新旧回答和调用来源。逐项检查准入、审批与真实曝光 |

## 第一次运行

用 Git 克隆，后续的发布检查需要提交记录。以下命令从仓库根目录执行，部署手册会单独提示何时进入 `helm/`。

~~~sh
git clone https://github.com/lovezhl456-sys/helm-agent.git
cd helm-agent
~~~

### 体验桌面工作台

准备 Git、Python 3.12、Docker BuildKit 和 Compose v2。按[首装步骤](helm/docs/deployment/README.md#1-从干净提交构建)构建镜像，在仓库外生成私有配置，初始化空库并启动。镜像内带 Java 21，无需在宿主机安装 JDK。手册示例地址为 `http://127.0.0.1:18081/practice/model-ui/`，如果改过端口，请使用实际映射值。

打开「工作流 → 场景模板中心 → 退款申请核验」，创建自己的副本。按[两次后端试运行](helm/docs/user-guide.md#1-先用两条输入验证退款核验流程)输入样例订单。**全程可不填模型密钥**，订单是合成数据，复核不会发起真实退款。

| 输入的订单 | 预期路径 | 如何确认 |
| --- | --- | --- |
| A1024 | 匹配订单，等待人工复核 | 点击「通过并继续」，核验单显示待售后处理 |
| Z9999 | 未匹配，跳过复核 | 返回补充订单编号的提示 |

在执行日志中分别打开两次请求，比较分支和返回值。要接入真实模型，请先查阅[配置来源和出站授权](helm/docs/deployment/README.md#5-配置模型和外部调用)。

### 只验证代码

第一组命令只需 Git 和 Python 3.12，检查源码布局、页面资源、接口文档和首装脚本。第二组在本机构建服务并运行五类后端检查。两组都不需要 Docker 或在线模型。

~~~sh
python3 -B helm/deploy/check-layout.py --require-tracked
python3 -B -m unittest discover -s helm/deploy/tests
~~~

~~~sh
# 需要 JDK 21 和 Maven 3.9，首次构建要下载依赖
mvn -B -ntp -f helm/backend/pom.xml package
python3 -B helm/deploy/verify.py quick --built
~~~

首次构建成功后，日常修改源码可直接运行 `python3 -B helm/deploy/verify.py quick`，它会使用本机 Maven 缓存离线重建。快速检查结束后，打开 `helm/backend/target/verify/latest.md`。要跑浏览器、MySQL 或原生函数测试，按[验收手册](helm/docs/verification.md)选择对应作业。

## 代码和运行边界

| 目录 | 内容 |
| --- | --- |
| [helm/frontend](helm/frontend/) | 保留顶层 HTML 地址。页面代码放在 [features](helm/frontend/features/)，跨页组件放在 [shared](helm/frontend/shared/) |
| [helm/backend](helm/backend/) | 一个 Spring Boot 应用。按业务拆分 [Java 包](helm/backend/src/main/java/local/modelui/)，覆盖编排、运行、接入、质量与发布 |
| [helm/deploy](helm/deploy/) | Docker 构建、Nginx、数据库初始化、发布校验与验收入口 |
| [helm/backend/tests](helm/backend/tests/) | [业务用例](helm/backend/tests/suites/)、[测试支持](helm/backend/tests/support/)、[浏览器脚本](helm/backend/tests/browser/)和[合成数据](helm/backend/tests/fixtures/) |
| [helm/docs](helm/docs/) | 使用、部署与开发文档 |

准备改代码时，先读[项目规范](AGENTS.md)，再按[代码导读](helm/docs/code-map.md)从一条请求定位入口、执行记录和对应测试。

默认部署只面向受信任的本机环境。单人模式信任可访问入口的本机用户，请勿直接映射到公网。仓库不提供模型密钥、业务数据库或已发布的客服实例。外部平台样例供离线核对契约，实际接入需单独联调。

画布使用的第三方代码、来源和许可见[组件声明](helm/frontend/wire-licenses/NOTICE.txt)。这些许可适用于声明中列出的组件。

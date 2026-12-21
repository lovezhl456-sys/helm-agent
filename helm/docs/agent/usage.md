# Helm Agent · 上手与示例

## 先确认下载了什么

整个项目的入口是仓库根目录，下一层有 `helm/frontend/`、`helm/backend/` 和 `helm/deploy/`。单独双击一个 HTML 文件无法运行持久化的工作台。只想理解一次请求时，可以先读[退款模板](../../frontend/shared/workflow/catalog.js)里的 `refund-intake`，再看[请求导读](../code-map.md)。

## 下载源码后先做一次本地检查

在 macOS 或 Linux 使用 Python 3.12，无需模型、数据库服务或 Docker。第一条检查模块依赖，第二条使用隔离夹具验证部署脚本。

~~~sh
python3 -B helm/backend/deploy/module_boundaries.py
python3 -B -m unittest discover -s helm/deploy/tests
~~~

预期没有结构违规，测试末尾为 `OK`。这两步能验证当前源码，不能据此声称工作台已经启动。

## 在有运行环境时体验工作台

首次启动需用 Git 检出项目，按[首装手册](../deployment/README.md)从干净提交构建并准备隔离环境。若已有授权测试环境，直接进入工作流的场景模板中心。

1. 选「退款申请核验」并创建自己的副本，点击「试运行」，选择「后端执行」。该模板使用合成订单，无需模型密钥。
2. 输入「收到订单 A1024 后发现配件缺失，我想申请退款。」在「复核申请」点击「通过并继续」。应经过 6 个节点，结果为待售后处理。
3. 回到草稿，输入「我想申请订单 Z9999 的退款。」应经过 5 个节点并提示补充订单编号，跳过人工复核。
4. 分别记下两个请求 ID，在「运行监控 → 执行日志」逐个打开，核对当时图的修订、走过的边和结果。[操作手册](../user-guide.md)给出具体输出。

没有新的请求 ID 时先核对是否选了回放。不要直接在正式服务验证模型、MCP、HTTP 写入或发布。

[查找源码](code-map.md) · [继续验证](development.md)

[文档目录](README.md) · [项目约定](../../../AGENTS.md) · [项目首页](../../../README.md)

# Helm Agent · 开发与验证

## 示例改动 · 让路由解释能说清缺少的字段

1. 先读[路由行为用例](../../backend/tests/suites/workflows/routing_boundaries.py)和[画布用例](../../backend/tests/suites/agents/agent_canvas_routes.py)，定位已有 `missingInput` 和命中记录。若回执已具备信息，先修改显示这些信息的页面。
2. 用同一问题分别构造规则与意图同时匹配、只有意图匹配但缺必填字段、均无匹配。检查选择的是哪条边、哪条边被跳过以及日志解释。普通扇出端口也要保持原行为。
3. 保存后重新打开工作流，比较新请求与旧日志。旧日志仍应使用原修订，不应用今天的图重算昨天的路径。

## 选择检查

先跑[源码检查](usage.md)。以下两条列出检查 ID、入口文件和依赖，**仅列举，不执行**。

~~~sh
python3 -B helm/deploy/verify.py list --job implementation
python3 -B helm/deploy/verify.py list --job quality
~~~

从[验收手册](../verification.md)选择实际套件。涉及修复与回归时核对[策略用例](../../backend/tests/suites/quality/quality_crosscheck.py)。缺依赖时写出限制，不得将列表输出当作通过。

## 完整 Git 检出

严格布局、公开输入扫描和发布构建需要 Git 元数据。按[根目录规范](../../../AGENTS.md)执行，GitHub 下载的源码 ZIP 不带提交历史。不要在解压目录里用新建 Git 仓库伪造版本。

仅查看说明无需重建镜像。网关与前端切换的检查先用[本地测试](../../deploy/tests/test_switch.py)，不动真实入口。

[查找源码](code-map.md) · [选择任务提示词](prompts.md)

[文档目录](README.md) · [项目约定](../../../AGENTS.md) · [项目首页](../../../README.md)

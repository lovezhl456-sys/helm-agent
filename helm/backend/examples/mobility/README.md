# 出行客服示例

这五组示例演示跨轮选路、人工转接、派单排查、取消费用核对、网点查询和投诉处理。场景按测试数据编写，报价和取消操作使用模拟回执。实际业务规则和安全处置流程需要接入方另行核实。

## 先试运行纯 Python 样例

在 `helm/backend` 目录运行以下两个命令，不需要模型密钥、数据库或已启动的服务。

```sh
python3 -B tests/mobility_routing.py
python3 -B tests/mobility_sessions.py
```

第一组核对策略和即将发布到函数中心的 Python 源码。第二组核对跨轮对话能否承接前一轮的子流程与回执。可查看 [取消策略](cancel.py)、[报价确认](confirmation.py) 和 [历史记录](turns.py)。

## 对接已有的隔离演示实例

[配置脚本](configure.py)面向已按上面场景建立的五个示例 Agent。每个 Agent 应有对应的业务子流程、意图标识和可编辑的人设模块。脚本会在指定实例发布函数、更新主图并改写所绑定的业务流程，不能对任意 Agent 直接套用。先在独立副本核对现有节点与示例的对应关系，尤其是复用同一条流程的其他 Agent。

在仓库之外准备 JSON 文件，键名依次为 `handoff`、`dispatch`、`cancel`、`branch`、`complaint`，每个值填入对应示例 Agent 的 UUID。五个标识必须互不相同。将本机隔离服务的 API 根地址和文件路径分别传给下方两个环境变量。API 根地址以 `/api/model-ui/v1` 结尾。

```sh
python3 -B examples/mobility/configure.py --base "$DEMO_API" --agent-map "$DEMO_AGENT_MAP"
```

如需核对旧 SQLite 演示库的调试回执，可用 [历史核对脚本](legacy_history.py)。默认只读并输出分类统计。仅在需要向该演示副本补写已核实的回执时添加 `--apply`。

```sh
python3 -B examples/mobility/legacy_history.py "$DEMO_DB" --agent-map "$DEMO_AGENT_MAP"
```

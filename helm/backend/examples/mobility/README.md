# 出行客服示例

只想了解多轮对话如何延续，先运行下面的两组测试。连接演示实例会改写工作流，请单独核对目标。

| 映射键 | 场景 | 跨轮核对点 |
| --- | --- | --- |
| `handoff` | 人工转接 | 用户拒绝自助后，下一轮是否仍重复挽留 |
| `dispatch` | 派单排查 | 区分新出现的定位问题和重复排查无效 |
| `cancel` | 取消费用 | 先报价再确认，确认须对应同一订单 |
| `branch` | 网点查询 | 补充地区后能否接续上轮的网点和事项 |
| `complaint` | 投诉处理 | 已有回执时沿原件跟进，避免重复提交 |

场景按测试数据编写，报价和取消操作使用模拟回执。实际业务规则和安全处置流程需要接入方另行核实。

## 先试运行纯 Python 样例

下文命令均从 `helm/backend` 运行。从仓库根目录进入时，先执行 `cd helm/backend`。示例测试按 Python 包运行，不需要模型密钥、数据库或已启动的服务。

```sh
python3 -B -m tests.suites.mobility.mobility_routing
python3 -B -m tests.suites.mobility.mobility_sessions
```

[选路用例](../../tests/suites/mobility/mobility_routing.py)核对策略和即将发布到函数中心的 Python 源码。[连续会话用例](../../tests/suites/mobility/mobility_sessions.py)核对跨轮对话能否承接前一轮的子流程与回执。两组都通过[示例加载器](../../tests/support/mobility.py)读取本目录的脚本。可查看 [取消策略](cancel.py)、[报价确认](confirmation.py) 和 [历史记录](turns.py)。

## 对接已有的隔离演示实例

[配置脚本](configure.py)面向已按上面场景建立的五个示例 Agent。每个 Agent 应有对应的业务子流程、意图标识和可编辑的人设模块。脚本会在指定实例发布函数、更新主图并改写所绑定的业务流程，不能对任意 Agent 直接套用。先在独立副本核对现有节点与示例的对应关系，尤其是复用同一条流程的其他 Agent。

在仓库之外准备 JSON 文件，使用表中全部五个键，每个值填入对应示例 Agent 的 UUID。五个标识必须互不相同。将本机隔离服务的 API 根地址和文件路径分别传给下方两个环境变量。API 根地址只接受本机回环地址，路径为 `/api/model-ui/v1`。脚本在写入前读取五个 Agent。后续按场景逐个修改，若中途失败请先核对已输出的场景名和实例修订。

```sh
python3 -B examples/mobility/configure.py --base "$DEMO_API" --agent-map "$DEMO_AGENT_MAP"
```

## 核对旧版演示回执

如需核对旧 SQLite 演示库的调试回执，可用 [历史核对脚本](legacy_history.py)。默认只读并输出分类统计。仅在需要向该演示副本补写已核实的回执时添加 `--apply`。

```sh
python3 -B examples/mobility/legacy_history.py "$DEMO_DB" --agent-map "$DEMO_AGENT_MAP"
```

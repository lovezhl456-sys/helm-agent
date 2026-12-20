"""R01、R02、R06 的旧版服务升级验收，只切换本次临时服务目录中的 JAR。

python3 -B -m tests.suites.operations.phase1_upgrade --baseline /path/to/service.jar [--mysql]
"""
import argparse
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import shutil

from tests.support.workflow import node
from tests.support.mysql_support import temporary_mysql
from tests.support.execution.approvals import (
    api_body,
    approved,
    pending,
    register,
    save,
    variable,
    workflow,
    writer,
)
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.runtime_support import ROOT


def upgrade(baseline, current):
    with Lab(seed=False, jar=baseline) as lab:
        rt = lab.rt
        assert rt.port not in (8080, 18080)
        assert not getattr(rt, "mydb", None) or rt.mydb.startswith("qa_")

        # 全部通过旧版真实接口创建。保留一个未决审批，一个带同名输出的 API 和一个开放会话。
        api = save(lab, "/http-apis", api_body(lab))["id"]
        lookup = save(lab, "/http-apis", api_body(lab, "GET", "session"))
        assert "outputScope" not in lookup, "请提供尚未启用输出命名空间的旧版服务包"
        verify = workflow(lab, [
            node("input", "start"), variable("order", "workflow", "B2048"),
            node("check", "human", dict(message="核对 {{vars.order}}")),
            writer(api, "vars.order"), node("out", "end", dict(template="{{apiResult.result}}"))])
        register(lab, {"approve": verify})
        original = lab.agent, lab.release
        rid = lab.turn()["runId"]
        old = rt.wait(rid, {"waiting_approval"})["pendingApproval"]
        assert "B2048" in old["prompt"] and "POST" not in old["prompt"]
        flow = workflow(lab, [
            node("input", "start"), variable("set", "session", "B2048"),
            node("lookup", "api", dict(apiId=lookup["id"], bindings={})), writer(api, "session.order"),
            node("out", "end", dict(template="{{apiResult.result}}"))])
        register(lab, {"legacy": flow})
        alias = lab.agent, lab.release
        lab.agent = lab.new_agent()
        lab.release = lab.register(lab.agent)
        path = f"/agents/{lab.agent}/sessions/{uid()}/turns"
        now = datetime.now(timezone.utc) - timedelta(seconds=5)

        def message(turn, seconds):
            when = (now + timedelta(seconds=seconds)).isoformat(timespec="milliseconds")
            return dict(channel="support", message="历史轮 " + turn, turnId=turn, userId="fixture", occurredAt=when)

        def dispatch(item, status=202):
            return lab.call("POST", path, item, status, source=True)

        first = message("A", 0)
        previous = dispatch(first)["runId"]
        assert lab.wait(previous)["request"]["status"] == "succeeded"
        assert not lab.model.writes
        rt.end()
        assert rt.process is None
        shutil.copy2(current, rt.dir / "acceptance-service.jar")
        rt.start()

        # 旧会话没有新的时间水位，必须从原受理请求恢复，重试仍返回同一编号。
        before = len(lab.model.posts)
        assert dispatch(first)["runId"] == previous
        assert dispatch(message("B", -1), 409)["error"]["code"] == "TURN_OUT_OF_ORDER"
        assert dispatch(message("B", 0), 409)["error"]["code"] == "TURN_TIME_AMBIGUOUS"
        assert len(lab.model.posts) == before
        second = dispatch(message("B", 1))["runId"]
        assert lab.wait(second)["request"]["status"] == "succeeded"

        # 旧提示没有冻结过写入对象，不能事后推定已批准。重新发起后应能正常核对和派发。
        lab.agent, lab.release = original
        lab.model.intent = "approve"
        assert rt.wait(rid, {"waiting_approval"})["pendingApproval"] == old
        failed = approved(lab, rid, old)
        assert failed["request"]["error"]["code"] == "APPROVAL_ACTION_CHANGED" and not lab.model.writes
        retry = lab.turn()["runId"]
        approved(lab, retry, pending(lab, retry), "B2048")

        # 不重存老接口、老流程或稳定版。返回对象只能写入 apiResult.session。
        lab.agent, lab.release = alias
        lab.model.intent = "legacy"
        report = lab.wait(lab.turn()["runId"])
        assert report["request"]["status"] == "succeeded" and report["request"]["releaseId"] == lab.release
        out = next(s["output"] for s in report["steps"] if s["nodeId"].endswith("_n_lookup"))
        assert out["session"]["order"] == "B2048" and out["apiResult"]["session"]["order"] == "ORDER-17"
        assert lab.model.writes == [{"order": "B2048"}, {"order": "B2048"}]
        print("旧包升级通过。旧审批缺少写入凭据时已阻断，重新确认可派发。旧 API 别名、会话顺序和幂等均正常。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True, help="可信的旧版服务 JAR 文件路径")
    parser.add_argument("--mysql", action="store_true")
    args = parser.parse_args()
    candidate = Path(os.environ.get("MODEL_UI_QUALITY_JAR") or ROOT / "target" / "model-ui-service.jar")
    for jar in (args.baseline, candidate):
        if not jar.is_file() or jar.suffix.lower() != ".jar":
            parser.error("请分别提供可读取的基线与待验收服务 JAR。")
    if args.baseline.samefile(candidate):
        parser.error("基线与待验收服务须来自不同的构建物。")
    with temporary_mysql() if args.mysql else nullcontext():
        upgrade(args.baseline, candidate)

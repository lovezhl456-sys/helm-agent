"""Q46–48。临时 Java、合成模型及隔离数据库，实测版本中心桌面操作。"""
import argparse
from contextlib import nullcontext
from http.server import ThreadingHTTPServer
from pathlib import Path
import subprocess
import threading

from mysql_support import temporary_mysql
from phase1_draft import envelope
from phase1_promotion_chain import prepare, pending_full, serve, state
from phase2_lifecycle import ap, draft, set_agent, versions
from quality_browser_fixture import Hub
from quality_review_knowledge import asset, library
from quality_support import Lab
from quality_us4 import until


def seed(lab):
    lib, _, _ = library(lab, "隔离售后手册", "退款以凭证为准")
    lab.agent = lab.new_agent(dict(name="退款助手 · 版本验收", libraries=[lib]))
    lab.release = lab.register(lab.agent)
    previous, stable, active, first, second = prepare(lab)
    pending = pending_full(lab, second)
    # 先冻结实验首档的准入报告，再做一次回归。两个有效报告不可相互替换。
    current = state(lab, second)
    job = lab.call("POST", ap(lab)+"/replays", dict(candidateId=current["candidateId"],
        baselineReleaseId=stable, cases=[dict(runId=serve(lab)["runId"])], selectedNodes=["answer"]))
    batch = until(lab, "/replays/"+job["batchId"], {"completed"})
    details = versions(lab, releaseId=active)
    assert details["version"]["latestBatch"]["batchId"] == batch["batchId"]
    assert len(details["batches"]) == 2 and batch["gateId"] != current["gateId"]
    approvals = details["experiments"][0]["approvals"]
    assert len(approvals) == 2 and all(a["reportVerified"] for a in approvals)
    frozen = next(a for a in approvals if a["fromBps"] == 0)
    assert frozen["reportSummary"]["gateId"] == current["gateId"]
    assert frozen["reportDigest"] != details["batches"][0]["gate"]["reportDigest"]
    assert versions(lab, releaseId=previous)["restore"]["allowed"]
    # 真实创建 13 份发布物，从第二页检索上一稳定版。所有草稿使用同一 Agent 和稳定基线。
    for number in range(10):
        set_agent(lab, opening=f"历史开场白 {number}")
        lab.call("POST", ap(lab)+"/draft-candidates",
                 dict(envelope(draft(lab)), baseReleaseId=stable, reason="校验版本翻页"), 201)
    set_agent(lab, persona="核对支付凭证后说明退款进度。", opening="请提供退款申请时间。")
    page = versions(lab)
    assert len(page["items"]) == 12 and page["nextCursor"]
    assert [v["releaseId"] for v in versions(lab, cursor=page["nextCursor"])["items"]] == [previous]
    return dict(agentId=lab.agent, libraryId=lib, previous=previous, stable=stable, active=active,
                first=first, second=second, latest=batch["batchId"], latestGate=batch["gateId"],
                oldGate=current["gateId"], approval=pending["approvalId"], frozen=frozen)


def browser(lab):
    meta = seed(lab)
    saved = draft(lab)
    with ThreadingHTTPServer(("127.0.0.1", 0), Hub) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        server.meta = dict(meta, origin=origin, fixture="phase2-versions")
        server.rt = lab.rt
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            subprocess.run(["node", "browser_phase2_versions.cjs", origin],
                           cwd=Path(__file__).parent, timeout=180, check=True)
        finally:
            server.shutdown()
            thread.join(5)
    # 页面在四个视口和主题组合中重复提交相同配置，只应各生成一份新候选。
    lab.rt.end()
    lab.rt.start()
    listing = versions(lab, limit=50)
    assert len(listing["items"]) == 15 and listing["stableReleaseId"] == meta["stable"]
    live = listing["occupying"]
    assert live["experimentId"] == meta["second"] and live["activeBps"] == 100
    assert live["pendingApproval"]["approvalId"] == meta["approval"]
    assert live["pendingApproval"]["status"] == "approved" and live["pendingApproval"]["targetBps"] == 10000
    assert draft(lab) == saved and asset(lab, "GET", ap(lab))["config"]["opening"] == "请提供退款申请时间。"
    restored = versions(lab, sourceKind="restore")["items"]
    assert len(restored) == 1 and restored[0]["restoreFromReleaseId"] == meta["previous"]
    assert restored[0]["baseReleaseId"] == meta["stable"] and not lab.model.writes
    print("重启读回通过。草稿、两类候选、当前稳定版、实验 1% 及待生效审批记录互不覆盖。")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--mysql", action="store_true")
    args = cli.parse_args()
    with temporary_mysql() if args.mysql else nullcontext(), Lab(seed=False) as service:
        browser(service)

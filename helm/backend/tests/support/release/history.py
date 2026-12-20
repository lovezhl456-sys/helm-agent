"""为版本列表和桌面操作生成跨页历史及冻结的审批证据。"""
from tests.support.release.draft import envelope
from tests.support.release.promotion import prepare, pending_full, serve, state
from tests.support.release.versions import ap, draft, set_agent, versions
from tests.support.quality.knowledge import library
from tests.support.quality.repairs import until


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

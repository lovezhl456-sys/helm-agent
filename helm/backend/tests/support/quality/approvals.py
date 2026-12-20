"""提交分阶段申请与检查人工停流回执。"""
from tests.support.identity import uid


def submit(lab, path):
    current = lab.call("GET", path)
    return lab.call("POST", path+"/approvals", dict(
        expectedRevision=current["revision"], stageId=current["nextStageId"],
        fromBps=current["activeBps"], targetBps=current["targetBps"],
        reportDigest=current["reportDigest"]))


def close_experiment(lab, path, reason):
    old = lab.call("GET", path)
    request = dict(expectedRevision=old["revision"], reason=reason)
    key = uid()
    row = lab.call("POST",path+"/stop",request,key=key)
    assert lab.call("POST",path+"/stop",request,key=key)["revision"] == row["revision"]
    assert row["activeBps"] == 0 and not row.get("pendingApproval") and not row.get("nextStageId")
    assert row["closure"]["previousBps"] == old["activeBps"] and row["closure"]["reason"] == reason
    return row

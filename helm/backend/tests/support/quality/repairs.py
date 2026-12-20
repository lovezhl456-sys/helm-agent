"""修复提案、等待任务与人工确认。"""
import json
from tests.paths import QUALITY_FIXTURES
import time


CHANGES = json.loads((QUALITY_FIXTURES / "changes.json").read_text())


def until(lab, path, states, timeout=35):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        row = lab.call("GET", path)
        if row["status"] in states:
            return row
        if row["status"] in {"failed", "cancelled", "rejected"}:
            raise AssertionError((path, row.get("error"), row.get("status")))
        time.sleep(.1)
    raise AssertionError((path, "timeout", row.get("status")))


def create(lab, patch, **extra):
    return lab.call("POST", f"/agents/{lab.agent}/repairs", {
        "baseReleaseId": lab.release, "dependencySelection": patch, **extra})


def decision(lab, repair, approve=True, **extra):
    return lab.call("POST", "/repairs/" + repair["repairId"] + "/decisions", {
        "expectedRevision": repair["revision"], "proposalDigest": repair["proposalDigest"],
        "decision": "approve" if approve else "reject", "reason": "隔离验收"}, **extra)

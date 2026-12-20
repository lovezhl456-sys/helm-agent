"""任务容量设置、回执观察、未受理与取消检查。"""
from tests.support.identity import stamp, uid


def settings(rt, **limits):
    rt.extra_env.update({"MODEL_UI_RUN_" + key: str(value) for key, value in limits.items()})


def observe(rt):
    code, data = rt.api("GET", "/operations")
    assert code == 200, (code, data)
    counts = data["capacity"]
    assert counts["total"] == counts["online"]["total"] + counts["debug"]["total"]
    for lane in ("debug", "online"):
        group = counts[lane]
        assert group["total"] == group["running"] + group["queued"] + group["suspended"]
        assert group["suspended"] == group["approvals"] + group["breakpoints"]
        assert group["total"] == sum(a["total"] for a in group["agents"])
    return counts


def cancel(rt, rid):
    assert rt.api("POST", "/runs/" + rid + "/cancel", {})[0] == 200


def waiting(rt, rid):
    return rt.wait(rid, {"waiting_approval"})["pendingApproval"]["approvalId"]


def online(lab, message):
    path = f"/agents/{lab.agent}/sessions/{uid()}/turns"
    key = uid()
    body = dict(channel="support", occurredAt=stamp(), message=message, turnId=uid())
    return lambda code=202: lab.call("POST", path, body, code, key=key, source=True)


def rejected(data, lane, reason):
    error = data["error"]
    assert error["code"] == "RUN_CAPACITY" and error["lane"] == lane and error["reason"] == reason, error

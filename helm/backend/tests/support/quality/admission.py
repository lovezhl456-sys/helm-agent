"""生成通过准入的测试候选和对应的回归报告。"""
from tests.support.quality.repairs import CHANGES, create, until
from tests.support.quality.standards import policy as configure


def qualified(lab):
    from tests.support.quality.standards import publish
    if not lab.call("GET", f"/agents/{lab.agent}/policy").get("activeVersion"):
        publish(lab, "refund")
    configure(lab, repairMode="auto", gates=[{"itemId": "refund", "mode": "observe"}])
    lab.model.answers["回归评测"] = {"scores": [{"itemId": "refund", "status": "pass", "reason": "测试回执"}]}
    existing = lab.call("GET", f"/requests?agentId={lab.agent}")["items"]
    turn = next((t for t in existing if t["status"] == "succeeded"), None)
    if turn is None:
        turn = lab.turn()
        lab.wait(turn["runId"])
    req = create(lab, CHANGES[1], cases=[{"runId": turn["runId"]}])
    repair = until(lab, "/repairs/" + req["repairId"], {"completed"})
    candidate = lab.call("GET", "/candidates/" + repair["candidateId"])
    batch = until(lab, "/replays/" + repair["batchIds"][0], {"completed"})
    gate = lab.call("GET", "/gates/" + batch["gateId"])
    assert gate["decision"] == "pass", gate
    return dict(candidateId=repair["candidateId"], gateId=gate["gateId"],
                reportDigest=gate["reportDigest"], releaseId=candidate["releaseId"],
                batchId=batch["batchId"], runId=turn["runId"], standardVersion=batch["targetStandardVersion"])

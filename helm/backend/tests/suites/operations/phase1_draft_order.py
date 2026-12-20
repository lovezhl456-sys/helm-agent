"""R01、R08。仅改变边的相对顺序，验证草稿差异、最终输出、回放覆盖及审批对象。"""
import argparse
from contextlib import nullcontext
from copy import deepcopy

from tests.support.workflow import edge, node
from tests.support.mysql_support import temporary_mysql
from tests.support.execution.approvals import api_body, approved, pending, save, variable, writer
from tests.support.release.draft import envelope
from tests.support.quality.knowledge import asset
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.standards import policy, publish
from tests.support.quality.repairs import until


def setup(lab, *, approval=False):
    lab.agent = lab.new_agent()
    agent = "/agents/" + lab.agent
    wf = "/workflows/" + asset(lab, "GET", agent)["workflowId"]
    canvas = asset(lab, "GET", wf)
    g = canvas["graph"]
    end = next(n for n in g["nodes"] if n["type"] == "end")
    g["edges"].remove(next(e for e in g["edges"] if e["to"] == end["id"]))
    g["nodes"] += [variable("left", "workflow", "A1024"), variable("right", "workflow", "B2048"),
                   node("collector", "merge")]
    g["edges"] += [edge("answer", "left"), edge("answer", "right"), edge("left", "collector")]
    if approval:
        api = save(lab, "/http-apis", api_body(lab))
        g["nodes"] += [node("verify", "human", dict(message="确认订单 {{vars.order}}")),
                       writer(api["id"], "vars.order")]
        g["edges"] += [edge("right", "verify"), edge("verify", "collector"), edge("collector", "send"),
                       edge("send", end["id"])]
        end["config"]["template"] = "{{apiResult.result}}"
    else:
        g["nodes"] += [node("first", "prompt", dict(template="甲")), node("second", "prompt", dict(template="乙")),
                       node("combined", "merge", dict(separator="paragraph"))]
        g["edges"] += [edge("right", "collector"), edge("collector", "first"), edge("collector", "second"),
                       edge("first", "combined"), edge("second", "combined"), edge("combined", end["id"])]
        end["config"]["template"] = "{{vars.order}} / {{text}}"
    asset(lab, "PUT", wf, dict(graph=g, revision=canvas["revision"]))
    lab.release = lab.register(lab.agent)
    return agent, wf, g


def reorder(lab, agent, wf, graph, side, key):
    draft = deepcopy(graph)
    edges = draft["edges"]
    if side:
        a, b = [i for i, item in enumerate(edges) if item[side] == key]
        edges[a], edges[b] = edges[b], edges[a]
    else:
        # 移动一条独占两端的边，不会影响任何节点的相对顺序。
        edges.insert(0, edges.pop())
    revision = asset(lab, "GET", wf)["revision"]
    asset(lab, "PUT", wf, dict(graph=draft, revision=revision))
    preview = lab.call("GET", agent + "/releases")
    body = dict(envelope(preview), baseReleaseId=lab.release, reason="隔离核对分支顺序")
    path = agent + "/draft-candidates"
    if not side:
        assert not preview["draftChanges"]
        assert lab.call("POST", path, body, 409)["error"]["code"] == "DRAFT_UNCHANGED"
        return
    expected = "outputOrder" if side == "from" else "inputOrder"
    change, = preview["draftChanges"]
    assert (change["objectKind"], change["nodeId"], change["fieldPath"]) == ("workflow", key, expected)
    assert change["beforeRef"] != change["afterRef"] and change["operation"] == "修改"
    receipt = lab.call("POST", path, body, 201)
    assert lab.call("POST", path, body, 201) == receipt
    assert lab.call("GET", "/candidates/" + receipt["candidateId"])["changes"] == [change]
    return receipt["candidateId"], expected


def trial(lab, agent):
    session = asset(lab, "POST", agent + "/sessions", dict(id=uid()))
    result = asset(lab, "POST", agent + "/sessions/" + session["id"] + "/turns",
                   dict(id=uid(), message="核对订单"), (202,))
    return result["runId"]


def verify_order(lab):
    agent, wf, g = setup(lab)
    publish(lab)
    policy(lab, gates=[dict(itemId="refund", mode="must")])
    lab.model.answers["回归评测"] = {"scores": [dict(itemId="refund", status="pass", reason="已核实回复")]}
    rid = lab.turn("核对订单")["runId"]
    stable = "B2048 / 甲\n\n乙"
    assert lab.wait(rid)["request"]["outputs"][0]["text"] == stable
    reorder(lab, agent, wf, g, None, None)
    assert lab.rt.wait(trial(lab, agent))["outputs"][0]["text"] == stable
    candidates = set()
    for side, key, expected in [("from", "answer", "A1024 / 甲\n\n乙"), ("to", "combined", "B2048 / 乙\n\n甲")]:
        cid, field = reorder(lab, agent, wf, g, side, key)
        assert cid not in candidates
        candidates.add(cid)
        assert lab.rt.wait(trial(lab, agent))["outputs"][0]["text"] == expected
        job = lab.call("POST", agent + "/replays", dict(candidateId=cid, baselineReleaseId=lab.release,
                                                      cases=[dict(runId=rid)], selectedNodes=[]))
        url = "/replays/" + job["batchId"]
        report = until(lab, url, {"completed"})
        assert {n["nodePath"][-1] for n in report["selectedNodes"]} == {key}
        detail = lab.call("GET", url + "/cases/" + report["cases"][0]["caseId"])
        assert detail["baseline"]["outputs"][0]["text"] == stable
        assert detail["candidate"]["outputs"][0]["text"] == expected
        gate = lab.call("GET", "/gates/" + report["gateId"])
        covered, = gate["changeCoverage"]
        assert covered["nodeId"] == key and covered["fieldPath"] == field and covered["covered"]
        assert gate["decision"] == "pass"
    assert lab.wait(lab.turn("核对订单")["runId"])["request"]["outputs"][0]["text"] == stable


def verify_approval(lab):
    agent, wf, g = setup(lab, approval=True)
    rid = lab.turn("核对订单")["runId"]
    original = pending(lab, rid)
    reorder(lab, agent, wf, g, "from", "answer")
    # 草稿改序不能污染待批稳定版。本次批准仍应只发送当时的 B2048。
    approved(lab, rid, original, "B2048")
    trial_id = trial(lab, agent)
    approval = pending(lab, trial_id)
    assert lab.rt.decide(trial_id, approval["approvalId"], "approve")[0] == 200
    failed = lab.rt.wait(trial_id)
    assert failed["error"]["code"] == "APPROVAL_ACTION_CHANGED"
    assert lab.rt.node(trial_id, "collector")["output"]["vars"]["order"] == "A1024"
    assert lab.model.writes == [{"order": "B2048"}]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mysql", action="store_true")
    with temporary_mysql() if parser.parse_args().mysql else nullcontext(), Lab(seed=False) as test:
        verify_order(test)
        verify_approval(test)
        print("R08 节点出边、入边顺序差异与回放一致，无关移动无误报。R01 在途批准仍按原订单执行，改序换单被拦截。")

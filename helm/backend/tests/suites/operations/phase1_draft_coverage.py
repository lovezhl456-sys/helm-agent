"""R08。对同一草稿分别回放未走改动路径、接口降级和完整执行的历史请求。"""
import argparse
from contextlib import nullcontext

from tests.support.agent_workspace import graph
from tests.support.mysql_support import temporary_mysql
from tests.support.quality.knowledge import asset
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.standards import policy, publish
from tests.support.quality.repairs import until


def prepare(lab):
    definition = dict(name="查单", url=lab.model.url + "/orders", method="GET", auth={"mode": "none"},
                      inputs=[], outputs=[dict(name="count", path="count", type="integer")])
    api = asset(lab, "POST", "/http-apis", dict(id=uid(), definition=definition))
    sandbox = asset(lab, "POST", "/http-apis", dict(id=uid(), definition=dict(
        definition, name="查单沙箱", url=lab.model.url + "/sandbox")))
    flow = graph("退款查询", "{{apiResult.count}}")
    flow["nodes"].append(dict(id="order", name="核对订单", type="api", x=110, y=0,
                              config=dict(apiId=api["id"], bindings={})))
    flow["edges"] = [{"id": a+"_"+b, "from": a, "to": b, "port": "next"}
                     for a, b in [("in", "order"), ("order", "out")]]
    workflow = asset(lab, "POST", "/workflows", {"graph": flow})
    rule = dict(kind="rule", priority=90, field="question", op="contains", value="查退款")
    lab.agent = lab.new_agent(dict(flows=[dict(workflowId=workflow["id"], intent="refund",
                                             description="查询退款", priority=10, rule=rule)]))
    lab.release = lab.register(lab.agent)
    ap = "/agents/" + lab.agent
    hit = lab.wait(lab.turn("帮我查退款")["runId"])
    miss = lab.wait(lab.turn("你好")["runId"])
    assert hit["request"]["status"] == miss["request"]["status"] == "succeeded"
    assert lab.model.reads == ["/orders"]
    node = next(c["nodeId"] for c in hit["calls"] if c["targetId"] == api["id"])

    # 稳定版仅读 count。草稿同时改规则边和输出契约，要求返回非空的退款状态。
    definition["outputs"].append(dict(name="refundStatus", path="status", type="string", required=True))
    asset(lab, "PUT", "/http-apis/" + api["id"], dict(revision=1, definition=definition))
    wp = "/workflows/" + asset(lab, "GET", ap)["workflowId"]
    canvas = asset(lab, "GET", wp)
    edge = next(e for e in canvas["graph"]["edges"] if e.get("route", {}).get("kind") == "rule")
    edge["route"]["value"] = "退款"
    asset(lab, "PUT", wp, dict(graph=canvas["graph"], revision=canvas["revision"]))
    preview = lab.call("GET", ap + "/releases")
    body = {k: preview[k] for k in ("agentRevision", "workflowRevision", "dependencyDigest")}
    candidate = lab.call("POST", ap + "/draft-candidates",
                         dict(body, baseReleaseId=lab.release, reason="核对变更路径及接口必填输出"), 201)
    publish(lab)
    policy(lab, gates=[dict(itemId="refund", mode="must")], replayTargets=[
        dict(resourceId=api["id"], revision=r, access="read", sandboxId=sandbox["id"], sandboxRevision=1)
        for r in (1, 2)])
    # 故意让评测模型始终给通过。此处单独验证执行证据，避免评分恰好失败遮住准入漏洞。
    lab.model.answers["回归评测"] = {"scores": [dict(itemId="refund", status="pass", reason="回复符合要求")]}
    return candidate["candidateId"], hit["request"]["runId"], miss["request"]["runId"], node, edge["id"]


def coverage():
    with Lab(seed=False) as lab:
        cid, hit, miss, node, edge = prepare(lab)
        ap = "/agents/" + lab.agent

        def replay(run, value):
            lab.model.state = value
            task = lab.call("POST", ap + "/replays", dict(candidateId=cid, baselineReleaseId=lab.release,
                                                       cases=[{"runId": run}], selectedNodes=[]))
            url = "/replays/" + task["batchId"]
            batch = until(lab, url, {"completed"})
            assert node in {x["nodePath"][-1] for x in batch["selectedNodes"]}
            detail = lab.call("GET", url + "/cases/" + batch["cases"][0]["caseId"])
            gate = lab.call("GET", "/gates/" + batch["gateId"])
            assert detail["candidate"]["scores"][0]["status"] == "pass"
            assert not detail["candidate"].get("error")
            api = next(c for c in gate["changeCoverage"] if c["nodeId"] == node and c["objectKind"] == "api")
            route = next(c for c in gate["changeCoverage"] if c.get("edgeId") == edge)
            return detail, gate, api["covered"], route["covered"]

        def experiment(gate, expected):
            body = dict(candidateId=cid, baselineReleaseId=lab.release, gateId=gate["gateId"],
                        routingMode="user_hash", stages=[{"targetBps": 100}, {"targetBps": 10000}])
            return lab.call("POST", ap + "/experiments", body, expected)

        _, unseen, api, route = replay(miss, "accepted")
        assert not api and not route and unseen["decision"] == "blocked"
        assert experiment(unseen, 409)["error"]["code"] == "GATE_BLOCKED"

        broken, degraded, api, route = replay(hit, None)
        control = next(s for s in broken["baseline"]["steps"] if s["nodeId"] == node)
        step = next(s for s in broken["candidate"]["steps"] if s["nodeId"] == node)
        decision = next(d for d in broken["candidate"]["decisions"] if d["nodeId"] == node)
        assert not control.get("error") and control["output"]["apiResult"]["count"] == 0
        assert decision["resultSource"] == "sandbox" and decision["result"]["status"] == 200
        assert step["error"]["code"] == "API_OUTPUT_MISSING"
        assert route and not api and degraded["decision"] == "blocked", (
            degraded["decision"], degraded["changeCoverage"])
        assert experiment(degraded, 409)["error"]["code"] == "GATE_BLOCKED"

        fixed, passed, api, route = replay(hit, "accepted")
        success = next(s for s in fixed["candidate"]["steps"] if s["nodeId"] == node)
        assert not success.get("error") and success["output"]["apiResult"]["refundStatus"] == "accepted"
        assert route and api and passed["decision"] == "pass"
        assert experiment(passed, 201)["activeBps"] == 0
        assert lab.call("GET", ap + "/releases")["stableReleaseId"] == lab.release
        assert lab.model.reads == ["/orders"] + ["/sandbox"] * 4
        print("R08 规则边未命中、HTTP 200 但必填输出缺失均阻止建实验。相同草稿完整执行后可建 0% 实验。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mysql", action="store_true")
    with temporary_mysql() if parser.parse_args().mysql else nullcontext():
        coverage()

"""04-08、11、12-02。仅使用一次性库、本地模型替身及临时 Java 进程。"""
from tests.paths import BROWSER
import argparse
from contextlib import nullcontext
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import threading

from tests.support.mysql_support import temporary_mysql
from tests.support.desktop.quality_browser_fixture import Hub
from tests.support.quality.approvals import close_experiment, submit
from tests.support.quality.knowledge import asset, library
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.standards import policy, publish, end
from tests.support.quality.repairs import CHANGES, create, decision, until
from tests.support.quality.experiments import create as experiment, approve
from tests.support.runtime_support import await_value
from tests.support.team import Member, enable

SCORE = {"scores": [dict(itemId="refund", status="pass", reason="有原始凭证")]}
VIEWPORTS = [(1280, 800, "light"), (1280, 800, "dark"), (1920, 1080, "light"), (1920, 1080, "dark")]


def new_agent(lab, **cfg):
    lab.agent = lab.new_agent(cfg)
    lab.release = lab.register(lab.agent)
    return "/agents/"+lab.agent


def approvals(lab):
    """每种无效确认都必须保留原申请、原比例和零新增生效回执。"""
    prefix = new_agent(lab)
    exp, gate = experiment(lab, "user_hash", [dict(targetBps=100)])
    path = "/experiments/"+exp
    state = lab.call("GET", path)
    for wrong in (dict(targetBps=200), dict(fromBps=2**32), dict(stageId=uid()), dict(reportDigest="过期")):
        body = dict(expectedRevision=state["revision"], stageId=state["nextStageId"], fromBps=0,
                    targetBps=100, reportDigest=state["reportDigest"])
        lab.call("POST", path+"/approvals", {**body, **wrong}, code=409)
    assert not lab.call("GET", path)["approvals"]
    original = submit(lab, path)
    post = "/approvals/"+original["approvalId"]+"/decisions"
    old = lab.call("GET", path)
    body = dict(expectedRevision=original["revision"], experimentRevision=old["revision"], decision="approve")
    wrong_notes = [{}, *[dict(reason=v) for v in (None, 42, " ", "\u00a0\u3000\t", "验"*2001)]]
    for change in wrong_notes:
        lab.call("POST", post, {**body, **change}, code=400)
        lab.call("POST", post, dict(body, decision="reject", **change), code=400)
    body["reason"] = "核对后同意本次隔离首档"
    invalid = [dict(targetBps=10000), dict(fromBps=1), dict(reportDigest="旧"),
               dict(candidateId=uid()), dict(experimentId=uid()), dict(stageId=uid()),
               dict(expectedRevision=original["revision"] + 2**64),
               dict(experimentRevision=old["revision"] + .5), dict(experimentRevision=str(old["revision"]))]
    for change in invalid:
        lab.call("POST", post, {**body, **change}, code=409)
    current = lab.call("GET", path)
    assert current["pendingApproval"] == old["pendingApproval"] and current["activeBps"] == 0
    assert not current["effects"] and current["revision"] == old["revision"]
    rejected = lab.call("POST", post, dict(body, decision="reject", reason="驳回本次申请"))
    assert rejected["status"] == "rejected"
    lab.call("POST", post, body, code=409)
    assert not lab.call("GET", path)["effects"]
    pending = submit(lab, path)
    body.update(expectedRevision=pending["revision"], experimentRevision=pending["experimentRevision"])
    assert close_experiment(lab, path, "撤销过期申请")["status"] == "cancelled"
    lab.call("POST", "/approvals/"+pending["approvalId"]+"/decisions", body, code=409)
    assert not lab.call("GET", path)["effects"]
    cfg = dict(candidateId=gate["candidateId"], baselineReleaseId=lab.release, gateId=gate["gateId"],
               routingMode="user_hash", stages=[dict(targetBps=100)])
    exp = lab.call("POST", prefix+"/experiments", cfg)["experimentId"]
    path = "/experiments/"+exp
    good = approve(lab, exp)
    assert good["status"] == "applied"
    live = lab.call("GET", path)
    assert live["activeBps"] == 100 and len(live["effects"]) == 1
    assert good["effectId"] == live["effects"][0]["effectId"]
    close_experiment(lab, path, "结束隔离验证")
    print("放量申请、无效决定、驳回、撤销、迟到响应与幂等批准通过")


def repair_modes(lab):
    """在归因运行中收紧模式，再核对失败恢复和后续任务的授权范围。"""
    prefix = new_agent(lab)
    publish(lab)
    initial = lab.call("GET", prefix+"/policy")
    for invalid in (initial["revision"] + 0.5, str(initial["revision"]), initial["revision"] + 2**64):
        lab.call("PUT",prefix+"/policy",dict(expectedRevision=invalid,sections=dict(repairMode="auto")),code=409)
    unchanged = lab.call("GET",prefix+"/policy")
    assert unchanged["revision"] == initial["revision"] and unchanged["policy"]["repairMode"] == "confirm"
    policy(lab, repairMode="auto", gates=[dict(itemId="refund", mode="observe")],
           inspection=dict(idleSec=900, sampleBps=10000, riskKeywords=[]))
    turn = lab.turn("申请退款是否到账？")
    run = lab.wait(turn["runId"])
    assert run["request"]["status"] == "succeeded"
    lab.model.answers["会话深检"] = dict(findings=[dict(runId=turn["runId"], itemId="refund", status="fail",
        nodeId="answer",reason="不能仅依据受理状态承诺到账", evidence=[dict(message="output", index=0)])])
    lab.model.answers["回归评测"] = SCORE
    entered, resume = threading.Event(), threading.Event()

    def hold(_):
        entered.set()
        resume.wait(20)
        return dict(changes=[])

    lab.model.answers["工作流归因"] = hold
    try:
        lab.call("POST", end(lab, turn), dict(eventId=uid(),lastTurnId=turn["turnId"]), source=True)
        assert entered.wait(18), "归因未进入模型替身"
        original = lab.call("GET", "/repairs?agentId="+lab.agent)["items"][0]
        path = "/repairs/"+original["repairId"]
        assert original["status"] == "attributing" and original["repairMode"] == "auto"
        policy(lab, repairMode="confirm")
        assert lab.call("GET", prefix+"/policy")["policy"]["repairMode"] == "confirm"
        assert lab.call("GET", path)["repairMode"] == "auto"
        lab.call("POST", path+"/decisions", dict(expectedRevision=original["revision"], decision="approve",
                 proposalDigest="未完成", reason="测试"), code=409)
    finally:
        resume.set()
    failed = until(lab, path, {"failed"})
    assert failed["failedStep"] == "attributing" and not failed.get("candidateId")
    reason = dict(expectedRevision=failed["revision"], failedStep=failed["failedStep"], reason="补核历史调用")
    lab.call("POST", path+"/retries", dict(reason, failedStep="building"), code=409)
    lab.model.answers["工作流归因"] = dict(rootCause=dict(nodeId="answer",summary="核验到账回执",fieldPath="instruction"),
                                     changes=[CHANGES[1]])
    key = uid()
    restarted = lab.call("POST", path+"/retries", reason, key=key)
    assert lab.call("POST", path+"/retries", reason, key=key) == restarted
    past = until(lab, path, {"completed"})
    assert past["attempt"] == 2 and past["repairMode"] == "auto" and len(past["batchIds"]) == 1
    lab.call("POST", path+"/retries", dict(reason,expectedRevision=past["revision"]), code=409)
    later = create(lab, CHANGES[0], cases=[dict(runId=turn["runId"])])
    next_path = "/repairs/"+later["repairId"]
    waiting = until(lab, next_path, {"awaiting_confirmation"})
    assert waiting["repairMode"] == "confirm" and not waiting.get("candidateId")
    policy(lab, repairMode="auto")
    assert lab.call("GET", next_path)["repairMode"] == "confirm"
    decision(lab, dict(waiting,proposalDigest="不匹配"),code=409)
    assert not lab.call("GET", next_path).get("candidateId")
    key = uid()
    accepted = decision(lab, waiting, key=key)
    assert decision(lab, waiting, key=key) == accepted
    ready = until(lab, next_path, {"completed"})
    assert ready["approval"]["decision"] == "approve" and len(ready["batchIds"]) == 1
    decision(lab, ready, False, code=409)
    assert not lab.call("GET", "/experiments?agentId="+lab.agent)["items"]
    assert lab.call("GET",prefix+"/releases")["stableReleaseId"] == lab.release
    assert not lab.model.writes
    lab.model.answers.clear()
    print("自动归因中收紧授权、错误步骤拒绝、同键重试、人工确认与每任务一次回归通过")


def knowledge(lab):
    bound = []
    for suffix in ("A", "B"):
        lib, path, _ = library(lab, "受理手册"+suffix, "QA_EXCLUDED_"+suffix)
        revision = asset(lab, "GET", path)["revision"]
        asset(lab, "POST", path+"/faqs", dict(revision=revision, question="退款",
              answer="QA_RETAIN_"+suffix, tags=["售后"]))
        bound.append(lib)
    return bound


def model_item():
    return dict(itemId="refund", title="核实受理", condition="查询退款", judge="应核实到账回执", evidence=["申请回执"])


def generated(lab, prefix, sop, state="draft"):
    draft = lab.call("POST", prefix+"/standards/drafts", dict(generationMode="model", sop=sop))
    return await_value(lambda:lab.call("GET", prefix+"/policy?draftId="+draft["draftId"])["draft"],
                       lambda d:d["status"] == state, timeout=20)


def material(lab, sop):
    for post in reversed(lab.model.posts):
        messages = post.get("messages",[])
        if messages and "起草评测标准" in messages[0]["content"]:
            request = json.loads(messages[-1]["content"])
            if request.get("sop") == sop:
                return request
    raise AssertionError("没有对应材料请求")


def queued_change(lab, send, change, read):
    """先占住唯一的起草任务，改变后一个任务的授权前提，再放行。"""
    entered, resume = threading.Event(), threading.Event()
    seen = []
    def blocking(post):
        seen.append(json.loads(post["messages"][-1]["content"])["sop"])
        if len(seen) == 1:
            entered.set()
            resume.wait(20)
        return dict(items=[model_item()])

    original = lab.model.answers["起草评测标准草稿"]
    lab.model.answers["起草评测标准草稿"] = blocking
    try:
        try:
            send("排队对照")
            assert entered.wait(15)
            pending = send("授权已变化")
            change()
        finally:
            resume.set()
        final = await_value(lambda:read(pending["draftId"]),lambda row:row["status"] in ("draft","failed"),timeout=20)
        assert final["status"] == "failed" and seen == ["排队对照"]
    finally:
        lab.model.answers["起草评测标准草稿"] = original


def sources(lab, libs):
    prefix = new_agent(lab, libraries=libs, contentTags=["售后"])
    lab.model.answers["起草评测标准草稿"] = dict(items=[model_item()])
    first = generated(lab, prefix, "QA_SCOPE_1")
    submitted = material(lab, "QA_SCOPE_1")
    assert "QA_EXCLUDED" not in str(submitted)
    assert all("QA_RETAIN_"+part in str(submitted) for part in ("A","B"))
    snap = first["sourceSnapshot"]
    assert snap["contentTags"] == ["售后"] and snap["hasSop"] and len(snap["libraries"]) == 2
    assert {x["id"] for x in submitted["knowledge"]} == {
        chunk["id"] for lib in snap["libraries"] for chunk in lib["chunks"]}
    assert "QA_RETAIN" not in str(snap)
    old = asset(lab, "GET", prefix)
    queued_change(lab,
        lambda sop:lab.call("POST",prefix+"/standards/drafts",dict(generationMode="model",sop=sop)),
        lambda:asset(lab,"PUT",prefix,dict(revision=old["revision"],config=dict(old["config"],libraries=libs[:1]))),
        lambda key:lab.call("GET",prefix+"/policy?draftId="+key)["draft"])
    updated = asset(lab,"GET",prefix)
    second = generated(lab,prefix,"QA_SCOPE_2")
    removed = material(lab, "QA_SCOPE_2")
    assert "QA_RETAIN_A" in str(removed) and "QA_RETAIN_B" not in str(removed) and libs[1] not in str(removed)
    assert second["sourceSnapshot"]["agentRevision"] == updated["revision"]
    assert len(second["sourceSnapshot"]["libraries"]) == 1
    assert lab.call("GET",prefix+"/policy?draftId="+first["draftId"])["draft"]["sourceSnapshot"] == snap
    path = prefix+"/standards/drafts/"+second["draftId"]+"/decisions"
    body = dict(expectedRevision=second["revision"],decision="approve")
    for bad in (False, 42, "", "  ", "字"*2001):
        lab.call("POST",path,dict(body,reason=bad),code=400)
    assert not lab.call("GET",prefix+"/policy")["activeVersion"]
    lab.model.answers["起草评测标准草稿"] = dict(items=[dict(model_item(), requiresSession="未知控件")])
    bad = generated(lab,prefix,"QA_BAD","failed")
    assert bad["error"]["code"] == "INVALID_REQUEST"
    lab.model.answers["起草评测标准草稿"] = dict(items=[model_item()])
    print("标准生成仅使用绑定库及有效标签，取消绑定后请求移除，历史修订保留，错误类型生成失败")
    return lab.agent, first["draftId"]


def members(lab, libs, agent, historical):
    rt = lab.rt
    health = asset(lab,"GET","/health")
    owner = Member(rt,enable(rt))
    def member(name, chosen):
        resources = dict(agents=[agent],models=[health["defaultModel"]],knowledge=chosen)
        info = owner.call("POST","/team/members",dict(name=name,active=True,actions=["view","review","evidence"],
                          resources=resources),201)
        return Member(rt,info["accessKey"])

    limited, single, reviewer = member("无库",[]), member("只看当前",libs[:1]), member("有完整权限",libs)
    base = "/quality/agents/"+agent
    seen = base+"/policy?draftId="+historical
    full = reviewer.call("GET",seen)["draft"]
    assert len(full["sourceSnapshot"]["libraries"]) == 2
    for actor in (limited,single):
        draft = actor.call("GET",seen)["draft"]
        assert draft["sourceSnapshot"] == {"restricted":True} and "sop" not in draft
        actor.call("POST",base+"/standards/drafts/"+historical+"/decisions",
                   dict(expectedRevision=full["revision"],decision="approve",reason="历史来源受限"),403)
    count = len(lab.model.posts)
    limited.call("POST",base+"/standards/drafts",dict(generationMode="model",sop="无库"),403)
    assert count == len(lab.model.posts)
    ok = single.call("POST",base+"/standards/drafts",dict(generationMode="model",sop="仅当前库"))
    row = await_value(lambda:single.call("GET",base+"/policy?draftId="+ok["draftId"])["draft"],
                      lambda d:d["status"]=="draft",timeout=20)
    assert len(row["sourceSnapshot"]["libraries"]) == 1
    queued_change(lab,
        lambda sop:single.call("POST",base+"/standards/drafts",dict(generationMode="model",sop=sop)),
        lambda:owner.call("PUT","/team/members/"+single.principal["id"],dict(single.principal,active=False)),
        lambda key:reviewer.call("GET",base+"/policy?draftId="+key)["draft"])
    print("历史来源按调用者权限展示，排队时改绑或撤权均不会发送后续请求，有权限时正常起草")


def desktop(lab, libs):
    rows = []
    for width,height,theme in VIEWPORTS:
        new_agent(lab)
        exp,_ = experiment(lab,"user_hash",[dict(targetBps=100)])
        candidate = lab.agent
        new_agent(lab,libraries=libs,contentTags=["售后"])
        rows.append(dict(width=width,height=height,theme=theme,agentId=candidate,experimentId=exp,
                         sourceAgent=lab.agent))
    def proposal(post):
        sop = json.loads(post["messages"][-1]["content"])["sop"]
        item = model_item()
        if sop == "QA_INVALID_CONTROL":
            item["requiresSession"] = "不支持的选项"
        return dict(items=[item])
    lab.model.answers["起草评测标准草稿"] = proposal
    with ThreadingHTTPServer(("127.0.0.1",0),Hub) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        server.meta = dict(fixture="product-governance",origin=origin,rows=rows)
        server.rt = lab.rt
        worker = threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            subprocess.run(["node","desktop/browser_product_governance.cjs",origin],
                           cwd=BROWSER,timeout=180,check=True)
        finally:
            server.shutdown()
            worker.join(5)
    lab.rt.end()
    lab.rt.start()
    for entry in rows:
        approved = lab.call("GET","/experiments/"+entry["experimentId"])
        assert approved["activeBps"] == 100 and len(approved["effects"]) == 1
        assert [a["status"] for a in approved["approvals"]] == ["rejected","applied"]
        policy_view = lab.call("GET","/agents/"+entry["sourceAgent"]+"/policy")
        assert len(policy_view["versions"]) == 1
        selected = policy_view["selectedStandard"]
        assert selected["items"][0]["title"] == "经人工核实的退单标准"
        assert len(selected["sourceSnapshot"]["libraries"]) == 2
        assert len(policy_view["drafts"]) == 1 and policy_view["drafts"][0]["status"] == "draft"
        assert policy_view["drafts"][0]["items"][0]["title"] == "手动修正后的可选草稿"
        req = material(lab, str(entry["width"])+entry["theme"])
        assert "QA_EXCLUDED" not in str(req)
    assert not lab.model.writes
    print("重启后每次实验仅有一条生效记录，每个测试 Agent 仅发布一版人工审核的评测标准")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", action="store_true")
    parser.add_argument("--mysql", action="store_true")
    args = parser.parse_args()
    with temporary_mysql() if args.mysql else nullcontext(), Lab(seed=False) as lab:
        assert not args.mysql or lab.rt.mydb.startswith("qa_")
        approvals(lab)
        repair_modes(lab)
        libs = knowledge(lab)
        source_agent, draft_id = sources(lab, libs)
        if args.browser:
            desktop(lab, libs)
        members(lab, libs, source_agent, draft_id)

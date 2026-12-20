"""两种分流、逐次审批、缺标识和自动回滚。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import hashlib
import json
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.standards import publish, policy, end
from tests.support.runtime_support import await_value
from tests.support.quality.experiments import create, approve, effect, upstream, setup_write


def assert_delivery(lab, turn, expected_arm, expected_release, reason=""):
    """核对分组和实际执行，防止把未入组的稳定版流量当成 A 组。"""
    assignment = turn["assignment"]
    assert assignment["arm"] == expected_arm
    assert assignment["reason"] == reason
    assert assignment["assignedReleaseId"] == turn["releaseId"] == expected_release
    detail = lab.wait(turn["runId"])
    exposure = detail["exposure"]
    assert exposure["arm"] == expected_arm and exposure["reason"] == reason
    assert exposure["releaseId"] == exposure["assignedReleaseId"] == expected_release
    assert exposure["runId"] == turn["runId"]


def check_upstream_groups(lab, experiment, candidate_release):
    # 首轮没有分组，后补合法分组也不能改变本场会话的决定。
    without_group = uid()
    for group in ({}, upstream(experiment, "B")):
        turn = lab.turn(session=without_group, **group)
        assert_delivery(lab, turn, "excluded", lab.release, "missing_upstream_group")

    invalid_groups = [
        (upstream(uid(), "B"), "wrong_experiment"),
        (upstream(experiment, "B", 0), "stale_group"),
        (upstream(experiment, "bad"), "unknown_group"),
        ({"upstreamGroup": {"experimentId": experiment, "groupKey": "B"}}, "stale_group"),
    ]
    for group, reason in invalid_groups:
        turn = lab.turn(session=uid(), **group)
        assert_delivery(lab, turn, "excluded", lab.release, reason)

    baseline = lab.turn(session=uid(), **upstream(experiment, "A"))
    assert_delivery(lab, baseline, "A", lab.release)
    # 已入组会话也要保持首轮的分配，不能被后一轮输入带到其他版本。
    trial = uid()
    for group in ("B", "A"):
        turn = lab.turn(session=trial, **upstream(experiment, group))
        assert_delivery(lab, turn, "B", candidate_release)


def hash_rollout(lab):
    stages=[{"targetBps":p,"metrics":[{"metricId":"successRate","sampleUnit":"user","absoluteLimit":95}]}
            for p in (500,2000,5000,10000)]
    exp,g=create(lab,"user_hash",stages)
    base="/experiments/"+exp
    salt=lab.sql("SELECT json_extract(doc,'$.salt') FROM quality_experiments WHERE id=?",(exp,))[0][0]
    def bucket(user):
        text=json.dumps([exp,salt,user],separators=(",",":"))
        return int(hashlib.sha256(text.encode()).hexdigest()[:8],16)%10000
    # 独立计算 5% 内、50% 外两个用户，确定每档扩量后都能检查实际归属。
    user_b=next("user-"+str(i) for i in range(10000) if bucket("user-"+str(i))<500)
    user_a=next("user-"+str(i) for i in range(10000) if bucket("user-"+str(i))>=5000)
    for stage in stages[:-1]:
        approve(lab,exp)
        current=lab.call("GET",base)
        assert current["activeBps"]==stage["targetBps"]
        for user,arm in [(user_b,"B"),(user_a,"A")]:
            for i in range(2):
                turn = lab.turn("查询订单 " + str(i), session=uid(), userId=user)
                assert turn["assignment"]["bucket"] == bucket(user)
                assert_delivery(lab, turn, arm, g["releaseId"] if arm == "B" else lab.release)
        summary=lab.call("GET",base)["recommendation"]["metrics"][0]
        assert (summary["aSamples"],summary["bSamples"])==(1,1),summary
    approval=approve(lab,exp)
    assert approval["status"]=="applied" and lab.call("GET",base)["activeBps"]==10000
    policy(lab,repairMode="confirm",riskRules=[{"itemId":"refund","evidenceType":"rule",
          "condition":{"keyword":"已重复退款"},"action":"rollback"}])
    session=uid()
    turn=lab.turn("已重复退款",session=session,userId=user_b)
    assert turn["releaseId"]==g["releaseId"]
    lab.wait(turn["runId"])
    stopped=await_value(lambda:lab.call("GET",base),lambda r:r["status"]=="rolled_back")
    assert len(stopped["approvals"])==len(stopped["effects"])==4
    for sid in (session,uid()):
        t=lab.turn(session=sid,userId=user_b)
        assert t["releaseId"]==lab.release
        lab.wait(t["runId"])
    assert lab.call("GET",base)["postRollbackExposures"]==0


def approval_race(lab):
    exp,_=create(lab)
    url=f"/experiments/{exp}"
    current=lab.call("GET",url)
    pending=lab.call("POST",url+"/approvals",{"stageId":current["nextStageId"],"fromBps":0,
                     "targetBps":current["targetBps"],"expectedRevision":current["revision"],
                     "reportDigest":current["reportDigest"]})
    body={"reason":"竞争决定","expectedRevision":pending["revision"],"experimentRevision":pending["experimentRevision"]}
    barrier=Barrier(2)
    def decide(choice):
        barrier.wait(timeout=5)
        return lab.call("POST","/approvals/"+pending["approvalId"]+"/decisions",
                        {**body,"decision":choice},code=(200,409))
    with ThreadPoolExecutor(max_workers=2) as pool:
        decisions=list(pool.map(decide,["approve","reject"]))
    assert sum("error" in d for d in decisions)==1,decisions
    winner=next(d for d in decisions if "decision" in d)
    if winner["decision"]=="reject":
        winner=approve(lab,exp)
    assert lab.call("GET",url)["activeBps"]==0
    publish(lab,"new-standard")
    notice={"eventId":uid(),"stageId":winner["stageId"],"effectId":winner["effectId"],
            "targetBps":winner["targetBps"],"sourceRevision":1}
    ignored=lab.call("POST",url+"/effects",notice,source=True)
    assert not ignored["applied"] and ignored["reason"]=="stale_report",ignored
    detail=lab.call("GET",url)
    assert detail["activeBps"]==0 and detail["status"]=="invalidated"
    print("US7 并发相反决定只生效一次，报告失效后上游回执没有切流")


def run():
    with Lab(seed=False) as lab:
        api=setup_write(lab)
        exp,g=create(lab,stages=[{"targetBps":500,"metrics":[{"metricId":"successRate","absoluteLimit":95}]},{"targetBps":10000}])
        base="/experiments/"+exp
        approve(lab,exp,"reject")
        assert lab.call("GET",base)["activeBps"]==0
        approval=approve(lab,exp)
        assert lab.call("GET",base)["activeBps"]==0
        previous=effect(lab,exp,approval,1)
        assert lab.call("POST",base+"/effects",previous,source=True)["duplicate"]
        check_upstream_groups(lab, exp, g["releaseId"])
        pending=approve(lab,exp)
        assert lab.call("GET",base)["status"]=="pending_effect"
        policy(lab,repairMode="confirm",riskRules=[{"itemId":"refund","evidenceType":"rule",
              "condition":{"keyword":"已重复退款"},"action":"rollback"}],
              outcomeMappings=[{"actionType":"refund","targetId":api,"operationIdPath":"operationId",
                   "statusPath":"status","allowedSources":["node","callback"],"statusMap":{"accepted":"pending","credited":"succeeded"}}])
        lab.model.answers["会话深检"]={"findings":[]}
        manual=lab.turn("等待人工",session=uid(),**upstream(exp,"B"))
        human=lab.rt.wait(manual["runId"],{"waiting_approval"})
        token=human["pendingApproval"]["approvalId"]
        closing=lab.call("POST",end(lab,manual),{"eventId":uid(),"lastTurnId":manual["turnId"]},source=True)
        close_path="/inspections/"+closing["inspectionId"]
        assert lab.call("GET",close_path)["status"]=="collecting"
        paused=lab.turn("暂停连线",session=uid(),**upstream(exp,"B"))
        snap=await_value(lambda:lab.rt.snap(paused["runId"]),lambda r:bool(r["pendingBreakpoint"]))
        edge=snap["pendingBreakpoint"]["edgeId"]
        lab.model.hold_write.clear()
        slow=lab.turn("只办一笔",session=uid(),**upstream(exp,"B"))
        await_value(lambda:lab.model.writes,lambda w:len(w)==1)
        before=lab.call("GET",base)
        assert any(row["runId"]==slow["runId"] for row in before["pendingWrites"]),before["pendingWrites"]
        ses=uid()
        turn=lab.turn("已重复退款",session=ses,**upstream(exp,"B"))
        assert turn["releaseId"]==g["releaseId"]
        lab.wait(turn["runId"])
        stopped=await_value(lambda:lab.call("GET",base),lambda r:r["status"]=="rolled_back")
        assert next(x for x in stopped["approvals"] if x["approvalId"]==pending["approvalId"])["status"]=="invalidated"
        assert lab.rt.decide(manual["runId"],token,"approve")[0]==409
        assert lab.rt.api("POST",f"/runs/{paused['runId']}/breakpoints/{edge}/release",{})[0]==409
        for item in (manual,paused):
            assert lab.wait(item["runId"])["request"]["status"]=="cancelled"
        closed=await_value(lambda:lab.call("GET",close_path),lambda i:i["status"]=="completed")
        assert closed["deepCount"]==1
        print("US7 已停流人工节点与连线断点均拒绝放行，挂起时不提前深检")
        result=lab.wait(slow["runId"])
        lab.model.hold_write.set()
        assert result["request"]["status"]=="cancelled",result["request"]
        assert len(lab.model.writes)==1
        lab.rt.end(crash=True)
        lab.rt.start()
        late={"eventId":uid(),"effectId":pending["effectId"],"stageId":pending["stageId"],
              "targetBps":pending["targetBps"],"sourceRevision":2}
        assert not lab.call("POST",base+"/effects",late,source=True)["applied"]
        for s in (ses,uid()):
            r=lab.turn(session=s,**upstream(exp,"B"))
            assert r["releaseId"]==lab.release,r
            lab.wait(r["runId"])
        lab.call("POST",base+"/effects",{**previous,"eventId":uid()},source=True)
        assert lab.call("GET",base)["activeBps"]==0
        reissued=lab.call("POST",f"/agents/{lab.agent}/experiments",
                {"baselineReleaseId":lab.release,"candidateId":g["candidateId"],"gateId":g["gateId"],
                 "routingMode":"upstream","stages":[{"targetBps":500},{"targetBps":10000}]})
        next_exp=reissued["experimentId"]
        assert reissued["activeBps"]==0
        effect(lab,next_exp,approve(lab,next_exp),1)
        new=lab.turn(session=uid(),**upstream(next_exp,"B"))
        assert new["assignment"]["arm"]=="B"
        lab.wait(new["runId"])
        assert lab.call("GET",base)["postRollbackExposures"]==0
        assert len(lab.model.writes)==1
    with Lab() as lab:
        hash_rollout(lab)
    with Lab() as lab:
        approval_race(lab)
    print("US7 上游映射、在途写不重发、迟到回执、重新审批、哈希四次放量及全量回滚通过")


if __name__ == "__main__":
    run()

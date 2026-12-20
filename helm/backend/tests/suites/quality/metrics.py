"""对照样本去重、观察窗与阶段审批。"""
import json
import sqlite3
import time
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.runtime_support import await_value
from tests.support.quality.experiments import create, approve, effect, upstream
from tests.paths import QUALITY_FIXTURES as ROOT
from tests.support.quality.standards import policy
from tests.support.quality.outcomes import inject_call, event


def comparison_fixture(lab):
    """批量装入本隔离库的已归档请求，核对百分比与百分点，避免实发大量业务操作。"""
    metrics=[{"metricId":"resolutionRate","actionType":"refund","absoluteLimit":95,
              "sampleUnit":"operation","maxRegressionBps":100,"minSamplesPerArm":100},
             {"metricId":"complaintRate","actionType":"complaint","direction":"lower",
              "sampleUnit":"operation","minImprovementBps":500,"minSamplesPerArm":500},
             {"metricId":"refund","itemId":"refund","sampleUnit":"request","minSamplesPerArm":5}]
    policy(lab,stageDefaults=metrics)
    exp,gates=create(lab)
    app=approve(lab,exp)
    effect(lab,exp,app,1)
    base="/experiments/"+exp
    current=lab.call("GET",base)
    path=base+"/stages/"+current["currentStageId"]
    now=int(time.time()*1000)
    with sqlite3.connect(lab.rt.dir / "workflows.sqlite3") as c:
        def put(table,key,parent,status,**data):
            doc={"id":key,"agentId":lab.agent,"parentId":parent,"status":status,**data}
            c.execute(f"INSERT INTO quality_{table}(id,agent_id,parent_id,state,revision,created_ms,updated_ms,doc) VALUES(?,?,?,?,1,?,?,?)",
                      (key,lab.agent,parent,status,now,now,json.dumps(doc)))
        for arm in ("A","B"):
            release=lab.release if arm=="A" else gates["releaseId"]
            for n in range(100):
                run_id=uid()
                put("requests",run_id,uid(),"succeeded",runId=run_id,turnId=uid(),trafficSource="online",trafficPurpose="acceptance",releaseId=release)
                put("inspection_turns",run_id,None,"checked",passedItems={"refund":[dict(runId=run_id,turnId=run_id,message="input")]} if n<95 else {})
                put("exposures",run_id,exp,"executed",runId=run_id,arm=arm,releaseId=release,
                    experimentId=exp,stageId=current["currentStageId"])
                put("outcomes",uid(),run_id,"succeeded" if n<(98 if arm=="A" else 96) else "failed",
                    operationId=uid(),actionType="refund",runId=run_id)
                for j in range(5):
                    put("outcomes",uid(),run_id,"succeeded" if n*5+j<(10 if arm=="A" else 9) else "failed",
                        operationId=uid(),actionType="complaint",runId=run_id)
                put("outcomes",uid(),run_id,"failed",operationId=uid(),actionType="refund",runId=run_id,simulated=True)
    report=lab.call("GET",path+"/recommendation")
    resolution,complaint,custom=report["metrics"]
    assert custom["aSamples"]==custom["bSamples"]==95 and custom["unknown"]==10
    assert (resolution["a"],resolution["b"],resolution["decision"])==(98,96,"hold"),resolution
    assert round(complaint["improvementBps"])==1000 and complaint["decision"]=="recommend",complaint
    assert report["decision"]=="hold"
    next_stage=next(s for s in current["stages"] if s["stageId"]==current["nextStageId"])
    lab.call("POST",base+"/approvals",{"expectedRevision":current["revision"],"stageId":current["nextStageId"],
             "fromBps":current["activeBps"],"targetBps":next_stage["targetBps"],"reportDigest":report["reportDigest"]},code=409)


def run():
    with Lab() as lab:
        cfg=json.loads((ROOT/"stages.json").read_text())
        metric=cfg["metrics"][0]
        check=f"/agents/{lab.agent}/stage-checks"
        invalid=lab.call("POST",check,{"routingMode":"upstream","stages":[
                         {"targetBps":1000,"metrics":[{**metric,"sampleUnit":"user"}]}]})
        assert invalid["errors"]
        business={"metricId":"resolutionRate","sampleUnit":"operation","actionType":"refund",
                  "minSamplesPerArm":1,"absoluteLimit":95,"minCoverageBps":5000}
        policy(lab,stageDefaults=[metric,business],outcomeMappings=[{"actionType":"refund","targetId":"fixture-refund",
            "operationIdPath":"operationId","statusPath":"status","allowedSources":["node","callback"],
            "statusMap":{"accepted":"pending","credited":"succeeded","refused":"failed"}}])
        exp,_=create(lab,stages=cfg["stages"])
        base="/experiments/"+exp
        for i in range(4):
            app=approve(lab,exp)
            effect(lab,exp,app,i+1)
            detail=lab.call("GET",base)
            assert detail["activeBps"]==cfg["stages"][i]["targetBps"]
            if i==3:break
            path=base+"/stages/"+detail["currentStageId"]
            empty=lab.call("GET",path+"/recommendation")
            assert empty["decision"]=="observe",empty
            callback=f"/agents/{lab.agent}/outcome-events"
            if i==1:
                frozen=detail["reports"]
                settled=event("late-B","refused",3)
                lab.call("POST",callback,settled,source=True)
                assert lab.call("POST",callback,settled,source=True)["duplicate"]
                late=lab.call("GET",first_path+"/metrics")["metrics"][1]
                assert late["bSamples"]==2 and late["pending"]==0 and late["b"]==50,late
                assert lab.call("GET",path+"/metrics")["metrics"][1]["bSamples"]==0
                assert lab.call("GET",base)["reports"]==frozen
            for arm in ["A","B"]:
                sid=uid()
                for _ in range(2):
                    t=lab.turn(session=sid,**upstream(exp,arm,i+1))
                    lab.wait(t["runId"])
                operation=f"R-{i}-{arm}"
                inject_call(lab,t,operation)
                lab.call("POST",callback,event(operation,"credited",2),source=True)
                if i==0 and arm=="B":
                    first_path=path
                    inject_call(lab,t,"late-B")
            lab.wait(lab.turn(session=uid())["runId"])
            summary=await_value(lambda:lab.call("GET",path+"/metrics"),
                            lambda r:r["metrics"][1]["aSamples"]==r["metrics"][1]["bSamples"]==1 and
                                r["metrics"][1]["pending"]==int(i==0))
            row=summary["metrics"][0]
            assert row["aSamples"]==row["bSamples"]==1,row
            assert summary["excludedCount"]==1
            decision=lab.call("GET",path+"/recommendation")
            if i==0:
                assert decision["decision"]=="observe" and decision["metrics"][1]["bPending"]==1,decision
                lab.call("POST",base+"/approvals",dict(expectedRevision=detail["revision"],stageId=detail["nextStageId"],
                         fromBps=detail["activeBps"],targetBps=detail["targetBps"],reportDigest=decision["reportDigest"]),code=409)
                lab.call("POST",callback,event("late-B","credited",2),source=True)
                decision=await_value(lambda:lab.call("GET",path+"/recommendation"),
                          lambda report:report["metrics"][1]["bSamples"]==2 and report["metrics"][1]["pending"]==0)
            assert decision["decision"]=="recommend",decision
            policy(lab,stageDefaults=[{**metric,"minSamplesPerArm":9999}])
            assert lab.call("GET",path+"/recommendation")["decision"]=="recommend"
        assert len(lab.call("GET",base)["approvals"])==4
        policy(lab,repairMode="confirm",riskRules=[{"itemId":"refund","evidenceType":"metric","action":"rollback",
            "condition":{"field":"successRate","operator":"gte","value":100,"minCount":1}}])
        promoted=lab.turn(session=uid())
        assert promoted["releaseId"] != lab.release
        lab.wait(promoted["runId"])
        await_value(lambda:lab.call("GET",base),lambda row:row["status"]=="rolled_back")
        after=lab.turn(session=uid())
        assert after["releaseId"]==lab.release
        lab.wait(after["runId"])
        print("US8 四阶段批准、旧阶段迟到回执、重复去重与审批快照不变通过")
    with Lab() as lab:
        comparison_fixture(lab)
        print("US8 98% 与 96% 差两百分点、投诉率 2% 至 1.8% 的相对改善、模拟隔离通过")


if __name__ == "__main__":
    run()

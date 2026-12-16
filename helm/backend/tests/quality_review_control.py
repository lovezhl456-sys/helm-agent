"""R01、R02。审批、停流与模型触发条件只在临时运行库验证。"""
import hashlib
import json
from quality_support import Lab, stamp, uid
from quality_us2 import end, policy
from quality_us7 import create, approve, effect, upstream
from runtime_support import await_value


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


def lifecycle(lab):
    exp, gate = create(lab,"user_hash",[dict(targetBps=100)])
    url = "/experiments/"+exp
    assert approve(lab,exp,"reject")["status"] == "rejected"
    wait = submit(lab,url)
    previous = lab.call("GET",url)
    assert previous["canStop"] and not previous["canAppendStages"]
    cancelled = close_experiment(lab,url,"撤销后重拟")
    assert cancelled["status"] == "cancelled"
    late = dict(expectedRevision=wait["revision"], experimentRevision=previous["revision"],
                reason="已撤销的旧决定",decision="approve")
    lab.call("POST","/approvals/"+wait["approvalId"]+"/decisions",late,code=409)
    assert not lab.call("GET",url)["effects"]

    def fresh(mode):
        config = dict(stages=[dict(targetBps=100,metrics=[dict(metricId="successRate",absoluteLimit=95)])],routingMode=mode,candidateId=gate["candidateId"],
                      baselineReleaseId=lab.release,gateId=gate["gateId"])
        return lab.call("POST",f"/agents/{lab.agent}/experiments",config)["experimentId"]

    exp = fresh("user_hash")
    path = "/experiments/"+exp
    approve(lab,exp)
    stage = lab.call("GET",path)
    assert stage["activeBps"] == 100 and not stage.get("nextStageId") and stage["canAppendStages"]
    plan = dict(expectedRevision=stage["revision"],reason="追加独立审批阶段",stages=[dict(targetBps=2000)])
    for pct in (100,10,10001):
        lab.call("POST",path+"/stages",dict(plan,stages=[dict(targetBps=pct)]),code=(400,422))
    planned = lab.call("POST",path+"/stages",plan)
    assert planned["activeBps"] == 100 and planned["nextStageId"] and not planned.get("pendingApproval")
    assert [s["targetBps"] for s in planned["stages"]] == [100,2000]
    assert planned["stages"][0] == stage["stages"][0] and len(planned["planChanges"]) == 1
    lab.call("POST",path+"/stages",plan,code=409)
    # 缺少样本时即使已追加计划也必须阻断提审。
    lab.call("POST",path+"/approvals",dict(expectedRevision=planned["revision"],stageId=planned["nextStageId"],
             fromBps=100,targetBps=2000,reportDigest=planned["reportDigest"]),code=409)
    salt = lab.sql("SELECT json_extract(doc,'$.salt') FROM quality_experiments WHERE id=?",(exp,))[0][0]
    def bucket(u):
        data=json.dumps([exp,salt,u],separators=(",",":")).encode()
        return int(hashlib.sha256(data).hexdigest()[:8],16)%10000
    a = next(str(i) for i in range(100000) if bucket(str(i))>2000)
    b = next(str(i) for i in range(100000) if bucket(str(i))<100)
    blank = uid()
    for ident in ({},{"userId":b}):
        turn=lab.turn(session=blank,**ident)
        assert turn["assignment"]["arm"] == "excluded"
        lab.wait(turn["runId"])
    session=uid()
    for ident,arm in [(a,"A"),(b,"B")]:
        turn=lab.turn(session=session if arm=="B" else uid(),userId=ident)
        assert turn["assignment"]["arm"]==arm
        lab.wait(turn["runId"])
    assert approve(lab,exp)["status"]=="applied"
    assert lab.call("GET",path)["activeBps"]==2000
    stopped=close_experiment(lab,path,"人工停流")
    assert stopped["status"]=="stopped" and not stopped["canStop"]
    for sid in (session,uid()):
        t=lab.turn(session=sid,userId=b)
        assert t["releaseId"]==lab.release
        lab.wait(t["runId"])
    # 上游已批准但尚未切流，撤销后到达的回执不能重新激活旧实验。
    exp=fresh("upstream")
    held=approve(lab,exp)
    path="/experiments/"+exp
    close_experiment(lab,path,"撤回上游待生效申请")
    event=dict(eventId=uid(),effectId=held["effectId"],stageId=held["stageId"],
               sourceRevision=1,targetBps=100,occurredAt=stamp())
    assert not lab.call("POST",path+"/effects",event,source=True)["applied"]
    assert lab.call("GET",path)["activeBps"]==0


def risk(lab):
    exp,_=create(lab)
    path="/experiments/"+exp
    rule=dict(itemId="refund",evidenceType="model",action="rollback",
              condition={"keyword":"特殊词","minCount":12})
    p=policy(lab,repairMode="confirm",inspection={"idleSec":600,"sampleBps":10000},riskRules=[rule])
    for invalid in [dict(minCount=1),dict(keyword="词",minCount=0),dict(windowSec=60),dict(field="score")]:
        lab.call("PUT",f"/agents/{lab.agent}/policy",
                 dict(expectedRevision=p["revision"],sections=dict(riskRules=[dict(rule,condition=invalid)])),code=400)
    effect(lab,exp,approve(lab,exp),1)
    for count,proof in [(0,True),(1,True),(11,True),(12,False),(12,True)]:
        t=lab.turn("查进度"+"特殊词"*count,**upstream(exp,"B"))
        assert t["assignment"]["arm"]=="B"
        lab.wait(t["runId"])
        problem=dict(runId=t["runId"],itemId="refund",nodeId="answer",status="fail",
                     reason="特殊词"*12,evidence=[{"message":"output","index":0}] if proof else [])
        lab.model.answers["会话深检"]={"findings":[problem,problem]}
        event={"eventId":uid(),"lastTurnId":t["turnId"]}
        receipt=lab.call("POST",end(lab,t),event,source=True)
        lab.call("POST",end(lab,t),event,source=True)
        report=await_value(lambda:lab.call("GET","/inspections/"+receipt["inspectionId"]),
                           lambda r:r["status"]=="completed",timeout=20)
        hit=proof and count>=12
        status=lab.call("GET",path)
        assert report["deepCount"]==1 and len(report["findings"])==1
        actions=report["findings"][0]["actionRecords"]
        assert len(actions)==1 and actions[0]["action"]==("rollback" if hit else "review"),actions
        assert status["activeBps"]==(0 if hit else 5000)
        assert status["status"]==("rolled_back" if hit else "active")
    assert lab.sql("select count(*) from quality_rollbacks where parent_id=?",(exp,))[0][0]==1


def run():
    with Lab() as lab:
        lifecycle(lab)
    with Lab() as lab:
        risk(lab)
    return dict(issues=["R01","R02","R07"],staleApprovalRejected=True,oldAndNewSessionsRestored=True,
                keywordThreshold=12,rollbacks=1)


if __name__=="__main__":
    print(run())

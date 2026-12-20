"""009 复核。所有状态和批准限于每个用例新建的独立临时库。"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import threading

from tests.support.identity import stamp, uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.standards import end, policy, publish
from tests.support.quality.outcomes import event, inject_call
from tests.support.quality.experiments import approve, create as experiment, setup_write
from tests.support.runtime_support import await_value


def identity(lab):
    path=f"/agents/{lab.agent}/sessions/{uid()}/turns"
    body=dict(occurredAt=stamp(),message="只核实同一个订单",userId="one",turnId=uid(),channel="web")
    def post(payload,code=None):
        return lab.call("POST",path,payload,code=code,source=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        turns=list(pool.map(post,[body]*3+[dict(body,channel="partner")]))
    ids={x["runId"] for x in turns}
    assert turns[0]["runId"]==turns[1]["runId"]==turns[2]["runId"] and len(ids)==2
    for run in ids:lab.wait(run)
    post(dict(body,message="不同问题"),409)
    for user in (None,"someone"):
        other=dict(body,turnId=uid())
        if user:other.update(userId=user)
        else:other.pop("userId")
        denied=post(other,409)
        assert denied["error"]["code"]=="SESSION_USER_MISMATCH"
        assert body["message"] not in json.dumps(denied,ensure_ascii=False)
    assert len(lab.call("GET","/requests?agentId="+lab.agent)["items"])==2
    return dict(runs=sorted(ids),channels=2,retries=2,conflicts=3)


def inspection(lab,restart):
    setup_write(lab)
    first=publish(lab,"first")["standardVersion"]
    policy(lab,repairMode="confirm",inspection=dict(idleSec=300,sampleBps=10000,riskKeywords=["投诉"]))
    sid=uid()
    one=lab.turn("投诉，请核实第一笔退款",session=sid)
    lab.wait(one["runId"])
    second=publish(lab,"next")["standardVersion"]
    two=lab.turn("投诉，等待人工",session=sid)
    pending=lab.rt.wait(two["runId"],{"waiting_approval"})["pendingApproval"]
    route=end(lab,two)
    close=dict(eventId=uid(),lastTurnId=two["turnId"])
    body=dict(runId=two["runId"],itemId="next",status="fail",evidence=[{"message":"output","index":0}],reason="请补充核验")
    arrived=threading.Event()
    proceed=threading.Event()
    dispatch=[]
    def judge(req):
        dispatch.append(len(req["messages"]))
        arrived.set()
        if restart and len(dispatch)==1:proceed.wait(timeout=10)
        return dict(findings=[body])
    lab.model.answers["会话深检"]=judge
    lab.edit("UPDATE quality_sessions SET doc=json_set(doc,'$.lastActivityMs',0) WHERE id=?",(two["sessionKey"],))
    with ThreadPoolExecutor(2) as pool:
        late=pool.submit(lab.call,"POST",route,dict(eventId=uid(),lastTurnId=one["turnId"]),code=409,source=True)
        current=pool.submit(lab.call,"POST",route,close,source=True)
        path="/inspections/"+current.result()["inspectionId"]
        late.result()
    assert lab.call("GET",path)["status"]=="collecting" and not dispatch
    assert lab.rt.decide(two["runId"],pending["approvalId"],"approve")[0]==200
    assert arrived.wait(timeout=10),lab.call("GET",path)["status"]
    if restart:
        lab.rt.end(crash=True)
        proceed.set()
        lab.rt.start()
    lab.call("POST",route,close,source=True)
    result=await_value(lambda:lab.call("GET",path),lambda x:x["status"]=="completed",timeout=20)
    assert result["standardVersions"]==[first,second]
    assert [r["check"]["standardVersion"] for r in result["turns"]]==[first,second]
    assert len(result["turns"])==2 and result["deepCount"]==1
    assert len(result["findings"])==len(result["repairIds"])==1
    assert len(dispatch)==(2 if restart else 1)
    return dict(inspectionId=result["inspectionId"],versions=[first,second],turns=2,judgeAttempts=len(dispatch),
                finalJudgment=result["deepCount"],repairId=result["repairIds"][0],restart=restart)


def outcomes(lab):
    publish(lab)
    policy(lab,repairMode="confirm",inspection=dict(idleSec=600,sampleBps=10000),outcomeMappings=[dict(
        actionType="refund",targetId="fixture-refund",operationIdPath="operationId",statusPath="status",
        allowedSources=["fixture"],statusMap=dict(accepted="pending",credited="succeeded",refused="failed"))])
    lab.model.reply="已到账"
    turn=lab.turn("A-101 已收到退款吗")
    original=lab.wait(turn["runId"])
    assert original["request"]["outputs"][0]["text"]=="已到账"
    for key in ("R1","R2"):inject_call(lab,turn,key)
    def read():
        return {r["operationId"]:r for r in lab.call("GET",f"/outcomes?agentId={lab.agent}")["items"]}
    receipts=await_value(read,lambda d:len(d)==2)
    assert all(r["status"]=="pending" for r in receipts.values())
    lab.model.answers["会话深检"]=dict(findings=[dict(runId=turn["runId"],itemId="refund",nodeId="answer",
        operationId="R1",status="fail",reason="仅受理就声称已到账",evidence=[{"operationId":"R1"}])])
    closed=lab.call("POST",end(lab,turn),dict(eventId=uid(),lastTurnId=turn["turnId"]),source=True)
    route="/inspections/"+closed["inspectionId"]
    earlier=await_value(lambda:lab.call("GET",route),lambda r:r["status"]=="completed")
    def notify(ev):
        return lab.call("POST",f"/agents/{lab.agent}/outcome-events",ev,source=True)
    success=event("R1","credited",3)
    notify(success);notify(event("R1","accepted",1))
    assert notify(success)["duplicate"]
    notify(event("R2","credited",3));notify(event("R2","refused",3))
    receipts=read()
    assert receipts["R1"]["status"]=="succeeded" and receipts["R2"]["status"]=="conflict"
    notify(event("R2","refused",4))
    after=read()
    assert len(after)==2 and after["R2"]["status"]=="failed"
    latest=lab.call("GET",route)
    assert earlier["findings"][0]["findingId"]==latest["findings"][0]["findingId"] and latest["deepCount"]==1
    assert all(r["runId"]==turn["runId"] for r in after.values())
    return dict(runId=turn["runId"],R1="succeeded",R2=["conflict","failed"],
                originalFinding=latest["findings"][0]["findingId"],deepCount=1)


def review_boundaries(lab):
    """缺证时不得越过人工复核，错误摘要不能批准，后续策略不能改写旧任务。"""
    from tests.support.quality.repairs import CHANGES, decision, until
    publish(lab)
    policy(lab,repairMode="confirm",inspection=dict(idleSec=600,sampleBps=10000))
    turn=lab.turn("申请复核")
    rid=turn["runId"]
    lab.wait(rid)
    lab.model.answers["会话深检"]={"findings":[dict(runId=rid,itemId="refund",nodeId="answer",
        status="unknown",reason="需要补充核实",evidence=[])]}
    lab.model.answers["工作流归因"]={"rootCause":dict(nodeId="answer",fieldPath="instruction",summary="漏问申请时间"),
                                      "changes":[CHANGES[1]]}
    closed=lab.call("POST",end(lab,turn),dict(eventId=uid(),lastTurnId=turn["turnId"]),source=True)
    path="/inspections/"+closed["inspectionId"]
    def inspect():
        return lab.call("GET",path)
    before=await_value(inspect,lambda row:row["status"]=="completed")
    assert not before.get("repairIds")
    finding=before["findings"][0]["findingId"]
    def repair(code=None):
        return lab.call("POST",f"/agents/{lab.agent}/repairs",dict(findingIds=[finding],baseReleaseId=lab.release),code=code)
    def summary():
        code,result=lab.rt.api("GET",f"/request-logs/{rid}")
        assert code==200
        return result["request"]["inspection"]
    initial=summary()
    assert initial["incomplete"] and not initial["issue"]
    assert repair(409)["error"]["code"]=="FINDING_REVIEW_REQUIRED"
    for action in ["supplement","confirm"]:
        lab.call("POST",path+"/reviews",dict(expectedRevision=inspect()["revision"],findingId=finding,
            decision=action,reason="查验原始回执",evidenceRefs=[{"runId":rid,"nodeId":"answer"}]))
        if action=="supplement":
            assert repair(409)["error"]["code"]=="FINDING_REVIEW_REQUIRED"
    current=summary()
    assert current["issue"] and not current["incomplete"]
    taskId=repair()["repairId"]
    row=until(lab,"/repairs/"+taskId,{"awaiting_confirmation"})
    assert row["repairMode"]=="confirm"
    policy(lab,repairMode="auto")
    protected=repair()
    assert protected["repairId"]==taskId and protected["repairMode"]=="confirm"
    assert decision(lab,dict(row,proposalDigest="changed"),code=409)["error"]
    assert not lab.call("GET","/repairs/"+taskId).get("candidateId")
    assert decision(lab,row,False)["status"]=="rejected"
    return dict(inspectionId=closed["inspectionId"],findingId=finding,repairId=taskId,
                unknownBlocked=True,supplementBlocked=True,mode="confirm",staleDecision=409,candidates=0)


def hash_promotion(lab):
    policy(lab,stageDefaults=[dict(metricId="successRate",absoluteLimit=95)])
    exp,gate=experiment(lab,"user_hash")
    path="/experiments/"+exp
    approve(lab,exp)
    session=uid()
    first=lab.turn(session=session)
    assert first["assignment"]["arm"]=="excluded" and first["releaseId"]==lab.release
    lab.wait(first["runId"])
    salt=lab.sql("SELECT json_extract(doc,'$.salt') FROM quality_experiments WHERE id=?",(exp,))[0][0]
    def bucket(name):
        msg=json.dumps([exp,salt,name],separators=(",",":"))
        return int(hashlib.sha256(msg.encode()).hexdigest()[:8],16)%10000
    users=[next(f"test-{v}" for v in range(500) if (bucket(f"test-{v}")<5000)==pick) for pick in (True,False)]
    later=lab.turn(session=session,userId=users[0])
    assert later["assignment"]["arm"]=="excluded" and later["releaseId"]==lab.release
    lab.wait(later["runId"])
    for user in users:
        landed=lab.turn(session=uid(),userId=user)
        lab.wait(landed["runId"])
    approve(lab,exp)
    promoted=lab.turn(session=session,userId=users[0])
    assert promoted["releaseId"]==gate["releaseId"] and promoted["assignment"]["arm"]=="excluded"
    data=lab.wait(promoted["runId"])
    assert data["exposure"]["monitoringOnly"]
    policy(lab,riskRules=[dict(itemId="refund",evidenceType="rule",condition=dict(keyword="严重错误"),action="rollback")])
    fault=lab.turn("严重错误",session=session,userId=users[0])
    lab.wait(fault["runId"])
    await_value(lambda:lab.call("GET",path),lambda x:x["status"]=="rolled_back")
    for current in (session,uid()):
        fresh=lab.turn(session=current,userId=users[0])
        assert fresh["releaseId"]==lab.release
        lab.wait(fresh["runId"])
    assert lab.call("GET",path)["postRollbackExposures"]==0
    return dict(experimentId=exp,excluded=True,monitoringOnly=True,rollbackRunId=fault["runId"],postRollbackExposures=0)


if __name__=="__main__":
    result={}
    for label,action in [("identity",identity),("normal",lambda lab:inspection(lab,False)),
                         ("restart",lambda lab:inspection(lab,True)),("outcomes",outcomes),("review",review_boundaries),("hash",hash_promotion)]:
        with Lab() as lab:
            result[label]=action(lab)
            print(label,"通过",flush=True)
    print(json.dumps(result,ensure_ascii=False))

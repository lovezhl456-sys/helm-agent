"""故障窗口的黑盒测试。所有 kill 和库内时间推进只作用于本次 Lab 的临时进程和数据。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import http.client, json, os, shutil, sqlite3, time
from urllib.parse import quote
from tests.support.identity import stamp, uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.quality_baseline import start, JAR
from tests.support.runtime_support import await_value
from tests.support.quality.business import boot_business
from tests.support.authoring_fixture import AuthoringFixture

def reach(rt):
    await_value(lambda:(rt.dir/"barrier-reached").exists(),bool,timeout=12)

def migration():
    lab=Lab(seed=False)
    rt=lab.rt
    try:
        old=os.getenv("MODEL_UI_QUALITY_BASELINE")
        if old:
            start(rt,old)
            rt.end()
            shutil.copy2(os.getenv("MODEL_UI_QUALITY_JAR",JAR),rt.dir/"acceptance-service.jar")
        with ThreadPoolExecutor(1) as pool:
            boot=pool.submit(rt.start,"quality-migration")
            reach(rt)
            # start() 的健康检查与测试线程并发，保留进程引用至检查结束。
            rt.process.kill()
            rt.process.wait(8)
            try:boot.result(10)
            except AssertionError:pass
            else:raise AssertionError("迁移中断后服务不应报告已启动")
            rt.end()
        assert rt.sql("pragma user_version")==[(4 if old else 0,)]
        assert rt.sql("select count(*) from sqlite_master where name like 'quality_%'")==[(0,)]
        rt.start()
        assert rt.sql('pragma user_version')==[(8,)]
        assert not rt.sql("pragma foreign_key_check")
    finally:lab.__exit__(None,None,None)

def privacy(lab):
    secret="Q9"+uid().replace("-","")
    turn=lab.turn("退款查询 password="+secret,userId=secret)
    run=turn["runId"]
    detail=lab.wait(run)
    assert secret not in json.dumps(detail)
    assert secret in lab.sql("select input_text from runs where id=?",(run,))[0][0]
    for path in ("/runs/"+run,"/runs/"+run+"/events","/runs/"+run+"/timeline","/request-logs/"+run,
                 "/request-logs","/node-logs","/runs/"+run+"/nodes/answer","/quality/requests/"+run):
        code,_,raw=lab.rt.raw("GET",path)
        assert code==200 and secret.encode() not in raw,(path,code)
    for path in ("/node-logs","/request-logs","/quality/requests"):
        assert lab.rt.api("GET",path+"?q="+quote(secret))[1]["items"]==[],path
    path=f"/agents/{lab.agent}/sessions/{uid()}/turns"
    raw=json.dumps(dict(turnId=uid(),channel="online",message="无授权",occurredAt=stamp())).encode()
    key=uid()
    header={"Origin":lab.rt.origin,"Content-Type":"application/json","Idempotency-Key":key}
    for bad in (lab.signed("POST",path,raw,key,ts=int(time.time())-86400),lab.signed("POST",path,raw+b"x",key)):
        assert lab.rt.raw("POST","/quality"+path,raw,{**header,**bad})[0]==403
    assert lab.sql("select count(*) from quality_requests")==[(1,)]

def crash_jobs(lab):
    rt=lab.rt
    await_value(lambda:rt.sql("select count(*) from quality_jobs where state!='done'"),lambda n:n==[(0,)])
    rt.end()
    rt.start(barrier="quality-lease")
    turn=lab.turn()
    lab.wait(turn["runId"])
    reach(rt)
    job=turn["runId"]
    assert lab.sql("select state from quality_jobs where id=?",(job,))==[("leased",)]
    # 模拟持有者超时后再返回。旧 owner 的完成更新必须失效。
    lab.edit("update quality_jobs set doc=json_set(doc,'$.owner','another','$.leaseUntil',1) where id=?",(job,))
    (rt.dir/"barrier-resume").touch()
    await_value(lambda:lab.sql("select state,json_extract(doc,'$.attempt') from quality_jobs where id=?",(job,)),
                lambda v:v==[("done",2)])
    assert lab.wait(job)["request"]["evidenceIndex"]["callCount"]>=1
    rt.end()
    (rt.dir/"barrier-resume").unlink()
    rt.start(barrier="quality-notify")
    path=f"/agents/{lab.agent}/sessions/{uid()}/turns"
    body=dict(turnId=uid(),message="提交后断开",occurredAt=stamp(),channel="support")
    key=uid()
    with ThreadPoolExecutor(1) as pool:
        future=pool.submit(lab.call,"POST",path,body,None,key,True)
        reach(rt)
        run=lab.sql("select id from quality_requests where json_extract(doc,'$.turnId')=?",(body["turnId"],))[0][0]
        rt.end(crash=True)
        try:future.result()
        except (OSError,http.client.HTTPException):pass
    rt.start()
    again=lab.call("POST",path,body,key=key,source=True)
    assert again["runId"]==run
    lab.wait(run)
    assert lab.sql("select count(*) from quality_requests where id=?",(run,))==[(1,)]

def lost_receipt(lab):
    tool=AuthoringFixture()
    try:
        boot_business(lab,tool)
        lab.model.hold_write.clear()
        item=lab.turn("退款")
        await_value(lambda:len(lab.model.writes),lambda x:x==1)
        lab.rt.end(crash=True)
        lab.model.hold_write.set()
        lab.rt.start()
        detail=lab.wait(item["runId"])
        assert detail["request"]["status"]=="failed",detail['request']
        assert detail["request"]["error"]["code"]=="API_OUTCOME_UNKNOWN",detail["request"]["error"]
        call=next(v for v in detail["calls"] if v["type"]=="api")
        assert call["status"]=="unknown" and not call["reusable"]
        assert len(lab.model.writes)==1
    finally:
        lab.model.hold_write.set()
        tool.close()

def stop_before_claim():
    """两条工作线程都已占用，另有 32 轮候选尚未派发。在深检中触发停流。"""
    from threading import Event
    from tests.support.quality.standards import policy, end
    from tests.support.quality.experiments import create, approve, effect, upstream
    with Lab() as lab:
        exp,candidate=create(lab)
        policy(lab,repairMode="confirm",inspection={"idleSec":600,"sampleBps":10000},
               riskRules=[dict(itemId="refund",evidenceType="model",action="rollback")])
        effect(lab,exp,approve(lab,exp),1)
        first=lab.turn("核实实际到账",**upstream(exp,"B"))
        lab.wait(first["runId"])
        lab.model.answers["会话深检"]={"findings":[dict(runId=first["runId"],itemId="refund",nodeId="answer",status="fail",
                                           reason="提前承诺到账",evidence=[{"message":"output","index":0}])]}
        resume=Event()
        def hold(_):
            resume.wait(15)
            return {"intent":"other"}
        lab.model.answers["候选意图"]=hold
        try:
            turns=[lab.turn("队列 "+str(i),**upstream(exp,"B")) for i in range(34)]
            assert lab.sql("SELECT count(*) FROM runs WHERE status='queued'")==[(32,)]
            p=f"/agents/{lab.agent}/sessions/{uid()}/turns"
            lab.call("POST",p,dict(message="超额",channel="support",occurredAt=stamp(),turnId=uid(),
                                    **upstream(exp,"B")),429,source=True)
            lab.call("POST",end(lab,first),dict(eventId=uid(),lastTurnId=first["turnId"]),source=True)
            report=await_value(lambda:lab.call("GET","/experiments/"+exp),lambda x:x["status"]=="rolled_back")
            assert report["activeBps"]==0
        finally:resume.set()
        await_value(lambda:lab.sql("select count(*) from runs where terminal_ms is null"),lambda n:n==[(0,)],timeout=30)
        queued=[turn["runId"] for turn in turns[2:]]
        placeholders=",".join("?"*len(queued))
        for name in ("quality_calls","quality_exposures"):
            key="parent_id" if name=="quality_calls" else "id"
            assert lab.sql(f"select count(*) from {name} where {key} in ({placeholders})",queued)==[(0,)]
        assert lab.sql(f"select count(*) from quality_requests where state='cancelled' and id in ({placeholders})",queued)==[(32,)]
        assert lab.wait(lab.turn("新会话",**upstream(exp,"B"))["runId"])["request"]["releaseId"]==lab.release

def run():
    migration()
    stop_before_claim()
    with Lab() as lab:
        privacy(lab)
        crash_jobs(lab)
        lost_receipt(lab)
        return dict(migrationRollback=True,queuedStoppedWithoutExposure=32,redactedEndpoints=8,staleWorkerIgnored=True,notifyRecovery=True,unknown=1,resends=0)
if __name__=='__main__':print(run())

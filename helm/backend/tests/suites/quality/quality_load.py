"""受理延迟包含 HTTP 往返。同一接口和临时库比较两版，受信入口另测。"""
from concurrent.futures import ThreadPoolExecutor
from math import ceil
from pathlib import Path
from time import perf_counter, sleep
import json,os,shutil
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.standards import end, policy, publish
from tests.support.runtime_support import await_value, request_of

COUNT,WORKERS=16,4

def dist(samples):
    s=sorted(samples)
    if not s:return None
    return {k:round(s[ceil(n*len(s))-1],2) for k,n in [("p50",.5),("p95",.95),("max",1)]}

def compare(jar=None,online=False):
    temp=Lab(seed=online,jar=jar)
    temp.rt.extra_env["MODEL_UI_TEST_TIMING"]="1"
    with temp as lab:
        lab.model.delay=.04
        if online:
            publish(lab)
            policy(lab,inspection={"idleSec":200,"sampleBps":10000})
            lab.model.answers["会话深检"]={"findings":[]}
            warm=lab.turn()
            lab.wait(warm["runId"])
        else:lab.rt.wait(lab.rt.create(request_of()))
        locks=lab.rt.dir/'lock-us.tsv'
        offset=len(locks.read_text().splitlines()) if locks.exists() else 0
        def submit(i):
            t=perf_counter()
            turn=lab.turn("查询订单 "+str(i)) if online else {"runId":lab.rt.create(request_of())}
            return turn,(perf_counter()-t)*1000
        def depth():return lab.sql("select count(*) from runs where terminal_ms is null")[0][0]
        samples=[]
        start=perf_counter()
        with ThreadPoolExecutor(WORKERS) as pool:
            jobs=[pool.submit(submit,i) for i in range(COUNT)]
            while not all(x.done() for x in jobs):
                samples.append(depth())
                sleep(.02)
        rows=[x.result() for x in jobs]
        ids={x["runId"] for x,_ in rows}
        assert len(ids)==COUNT
        samples.append(depth())
        await_value(depth,lambda n:n==0,timeout=30)
        runtime=perf_counter()-start
        total=lab.sql("select count(*) from runs where status='succeeded' and id in ("+",".join("?"*len(ids))+")",list(ids))[0][0]
        assert total==COUNT
        queue=peak=0
        if online:
            for turn,_ in rows:
                lab.call("POST",end(lab,turn),{"eventId":uid(),"lastTurnId":turn["turnId"]},source=True)
            peak=lab.sql("select count(*) from quality_inspections where state in ('queued','checking')")[0][0]
        lock_samples=[int(x)/1000 for x in locks.read_text().splitlines()[offset:]] if locks.exists() else []
        lab.rt.end(crash=True)
        restart=perf_counter()
        lab.rt.start()
        recovered=perf_counter()-restart
        if online:
            done=lambda:lab.sql("select count(*) from quality_inspections where state='completed'")[0][0]
            await_value(done,lambda n:n==COUNT,timeout=45)
            queue=lab.sql("select count(*) from quality_jobs where state!='done'")[0][0]
            assert queue==0
        assert depth()==0
        return dict(accepted=len(ids),succeeded=total,latencyMs=dist([t for x,t in rows]),runQueuePeak=max(samples),
                    runSeconds=round(runtime,2),lockMs=dist(lock_samples),writeTransactions=len(lock_samples),
                    restartSeconds=round(recovered,2),pendingInspectionsBeforeRestart=peak,
                    inspectionDrainSeconds=round(perf_counter()-restart-recovered,2) if online else None,
                    pendingAfter=queue)

def run():
    old=os.getenv("MODEL_UI_QUALITY_BASELINE")
    return dict(count=COUNT,concurrency=WORKERS,before=compare(old) if old else "未指定升级前的程序包",
                after=compare(),online=compare(online=True))
if __name__=="__main__":print(json.dumps(run(),ensure_ascii=False))

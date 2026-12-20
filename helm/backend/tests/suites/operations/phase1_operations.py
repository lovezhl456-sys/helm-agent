"""R11、R12。只在由本进程创建的临时库中校验跨 Agent 隔离及原文到期。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import json
from threading import Event
import time
from urllib.parse import urlencode

from tests.support.mysql.request_search import seed
from tests.support.mysql_support import temporary_mysql, dbsql
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.admission import qualified
from tests.support.quality.experiments import setup_write
from tests.support.execution.capacity import online, waiting, observe, cancel, settings, rejected
from tests.support.runtime_support import await_value, request_of


def queues():
    with Lab(seed=False) as lab, ThreadPoolExecutor(4) as workers:
        setup_write(lab)
        rt = lab.rt
        a = lab.agent
        b = lab.new_agent({"name": "普通物流咨询"})
        lab.register(b)
        pending = [online(lab, f"等待人工 {i}") for i in range(34)]
        replies = list(workers.map(lambda post: post((202,429)), pending))
        accepted = [x["runId"] for x in replies if "runId" in x]
        refused = [i for i,x in enumerate(replies) if "error" in x]
        for i in refused:
            rejected(replies[i], "online", "agent_suspended_limit")
        assert len(refused) == 4 and len(accepted) == 30
        approvals = list(workers.map(lambda run: waiting(rt, run), accepted))
        assert len(set(approvals)) == 30
        state = observe(rt)
        assert state["online"]["approvals"] == state["limits"]["agentSuspended"] == 30
        assert state["limits"]["onlineSuspended"] == 32
        # 另一 Agent 的待审图可使用共享余量，线上总预留到限后仍能接普通请求。
        setup_write(lab)
        shared = [online(lab,"等待人工")()["runId"] for _ in range(2)]
        for rid in shared:
            waiting(rt,rid)
        rejected(online(lab,"暂停连线")(429),"online","suspended_limit")
        assert lab.wait(lab.turn("物流查询",agentId=b)["runId"])["request"]["status"] == "succeeded"
        assert rt.wait(rt.create(request_of()))["run"]["status"] == "succeeded"
        rt.end(crash=True)
        rt.start()
        assert observe(rt)["online"]["approvals"] == 32
        assert waiting(rt,accepted[0]) == approvals[0]
        assert lab.wait(lab.turn("物流重试",agentId=b)["runId"])["request"]["status"] == "succeeded"
        cancel(rt,accepted[0])
        lab.agent=a
        retry=pending[refused[0]]
        issued=retry()["runId"]
        assert retry()["runId"] == issued
        waiting(rt,issued)
        assert not lab.model.writes
        list(workers.map(lambda rid:cancel(rt,rid),accepted[1:]+shared+[issued]))
        print("R11 34 次并发提问，30 个待审、2 个共享预留，独立 Agent 继续受理，重启和幂等通过。")


def fair():
    lab=Lab()
    settings(lab.rt,ONLINE_WORKERS=1)
    with lab:
        b=lab.new_agent({"name":"另一 Agent"})
        lab.register(b)
        start,release=Event(),Event()
        def reply(_):
            if not start.is_set():
                start.set()
                assert release.wait(15)
            return {"intent":"other"}
        lab.model.answers["候选意图"]=reply
        try:
            first=lab.turn()["runId"]
            assert start.wait(5)
            second=lab.turn()["runId"]
            third=lab.turn(agentId=b)["runId"]
        finally:
            release.set()
        for rid in (first,second,third):
            assert lab.wait(rid)["request"]["status"] == "succeeded"
        def started(rid):
            rows=lab.rt.api("GET",f"/runs/{rid}/timeline?limit=100")[1]["items"]
            return next(x["at"] for x in rows if x["kind"]=="run.started")
        assert started(first)<=started(third)<=started(second)
        print("R11 多 Agent 轮流领取，同一 Agent 先进先出。")


def retention(mysql):
    with Lab() as lab:
        rt=lab.rt
        values=["customer-t3@example.invalid", "test-extension-0099","东侧测试路六号","A482991"]
        question="联系邮箱 %s，分机 %s，地址 %s，查询订单 %s。" % tuple(values)
        turn=online(lab,question)
        rid=turn()["runId"]
        assert lab.wait(rid)["request"]["input"]==question
        gate=qualified(lab)
        assert gate["runId"]==rid
        def find(term):
            query=urlencode({"q":term,"agentId":lab.agent})
            status,data=rt.api("GET","/request-logs?"+query)
            assert status==200
            return data["items"],lab.call("GET","/requests?"+query)["items"]
        assert all(all(find(t)) for t in values)
        if mysql:
            assert rt.mydb.startswith("qa_")
            seed(lab,250)
        rt.end()
        old=int(time.time()*1000)-8*86_400_000
        def sql(q):
            if mysql:
                return dbsql(q,rt.mydb)
            if q.startswith("SELECT"):
                return str(lab.sql(q)[0][0])
            lab.edit(q)
        sql(f"UPDATE runs SET terminal_ms={old},updated_ms={old},created_ms={old}-50,queued_ms={old}-50")
        assert int(sql("SELECT count(*) FROM runs")) == (251 if mysql else 1)
        # 容器已监听端口，但应用还未恢复前，不能报告就绪或读出已过期正文。
        with ThreadPoolExecutor(1) as pool:
            boot=pool.submit(rt.start,barrier="before-startup-recovery")
            try:
                await_value(lambda:(rt.dir/"barrier-reached").exists(),bool,timeout=20)
                for path in ("/health", "/quality/requests/"+rid, "/runs/"+rid):
                    status,reply=rt.api("GET",path)
                    assert status==503 and reply["error"]["code"]=="SERVICE_STARTING", (path,status)
                    assert not reply["readReady"] and not reply["writeReady"]
                    assert values[0] not in json.dumps(reply)
            finally:
                (rt.dir/"barrier-resume").touch()
            boot.result(timeout=30)
        assert int(sql("SELECT count(*) FROM runs"))==0
        assert observe(rt)["retention"]["pending"]==0
        assert rt.api("GET","/runs/"+rid)[0]==404
        archive=lab.call("GET","/requests/"+rid)
        assert archive["request"]["archived"] and archive["request"]["contentExpired"]
        assert archive["steps"] and archive["calls"] and turn()["runId"]==rid
        assert all(find(rid))
        for term in values:
            assert term not in json.dumps(archive,ensure_ascii=False)
            assert not any(find(term)),term
        for table in ("quality_requests","quality_steps","quality_cases","quality_decisions","quality_calls"):
            assert int(sql(f"SELECT count(*) FROM {table} WHERE doc LIKE '%customer-t3@example.invalid%'"))==0
        assert not lab.call("GET","/requests?selection=1&agentId="+lab.agent)["items"]
        err=lab.call("POST",f"/agents/{lab.agent}/replays",dict(candidateId=gate["candidateId"],
            baselineReleaseId=lab.release,cases=[{"runId":rid}]),409)
        assert err["error"]["code"]=="EVIDENCE_EXPIRED"
        assert lab.call("GET","/gates/"+gate["gateId"])["stale"]
        print("R12 到期原文、工具调用与回归副本不可检索，按号可查，重复投递返回原编号，旧报告失效。")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--mysql",action="store_true")
    opts=parser.parse_args()
    with temporary_mysql() if opts.mysql else nullcontext():
        retention(opts.mysql)
        queues()
        fair()

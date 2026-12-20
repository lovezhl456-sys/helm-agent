"""隔离演练旧入口停写、服务复活、两端拒写、迟到回执补交与首写边界。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sqlite3
import time
from contextlib import closing

from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.standards import policy
from tests.support.quality.outcomes import event, inject_call
from tests.support.runtime_support import request_of, await_value, human_graph, model_graph
from tests.support.mysql_support import config, job, dbsql, attach


def start_blocked(rt):
    try:
        rt.start()
    except AssertionError:
        assert rt.process.poll() not in (0,None)
        assert "SOURCE_FROZEN" in rt.log.read_text()
        return
    raise AssertionError("停写标记存在时旧端仍启动成功")


def rehearse(return_early):
    with Lab() as old, TemporaryDirectory(prefix="mysql-handoff-") as directory:
        root=Path(directory)
        cfg=root/"mysql.json"
        db=config(cfg)
        snap=root/"final.sqlite"
        def control(operation,expected=None):
            return job(cfg,operation,snap,expect=expected,MODEL_UI_LEGACY_DIR=str(old.rt.dir))
        def scalar(q):
            return dbsql(q,db).strip()
        job(cfg,"init")
        rt=old.rt
        path="/agents/"+old.agent+"/outcome-events"
        policy(old,outcomeMappings=[{"actionType":"refund","targetId":"fixture-refund",
              "operationIdPath":"operationId","statusPath":"status","allowedSources":["fixture"],
              "statusMap":{"accepted":"pending","credited":"succeeded","refused":"failed"}}])
        turn=old.turn()
        old.wait(turn["runId"])
        inject_call(old,turn,"R-1")
        inject_call(old,turn,"R-2")
        url="/outcomes?agentId="+old.agent
        await_value(lambda: old.call("GET",url)["items"],lambda rows:len(rows)==2)
        key=rt.api("POST","/knowledge-bases",{"name":"待删除"})[1]["id"]
        other=rt.api("POST","/knowledge-bases",{"name":"预演名称"})[1]["id"]
        rehearsal=root/"earlier.sqlite"
        with closing(sqlite3.connect(rt.dir/"workflows.sqlite3")) as c, closing(sqlite3.connect(rehearsal)) as target:
            c.backup(target)
        assert rt.api("DELETE","/knowledge-bases/"+key,{"revision":1})[0]==200
        assert rt.api("PUT","/knowledge-bases/"+other,{"revision":1,"name":"最终名称"})[0]==200
        after=rt.api("POST","/knowledge-bases",{"name":"预演后新增"})[1]["id"]
        late=event("R-1","credited",4)
        old.call("POST",path,late,source=True)
        hold=rt.create(human_graph())
        rt.wait(hold,{"waiting_approval"})
        submitted=event("R-2","credited",5)
        start=time.monotonic()
        control("drain-source")
        assert rt.submit(request_of())[0]==503
        assert old.call("POST",path,submitted,code=503,source=True)["error"]["code"]=="SOURCE_MAINTENANCE"
        control("freeze-source","SOURCE_BUSY")
        job(cfg,"activate",expect="SOURCE_NOT_FROZEN")
        # 即使人工错误复用代次名，另一目标也不能修改本源标记或抢走恢复权限。
        different=root/"second-target.json"
        config(different,json.loads(cfg.read_text())["generation"])
        job(different,"init")
        for action in ("restore-source","drain-source","freeze-source"):
            job(different,action,snap,expect="SOURCE_GENERATION_MISMATCH",MODEL_UI_LEGACY_DIR=str(rt.dir))
        rt.end()
        start_blocked(rt)
        control("freeze-source")
        job(cfg,"import",rehearsal,expect="SOURCE_SNAPSHOT_MISMATCH")
        job(cfg,"activate",expect="SOURCE_SNAPSHOT_UNVERIFIED")
        job(cfg,"import",snap)
        job(cfg,"reconcile",snap)
        print("旧端停写至最终对账耗时",round(time.monotonic()-start,3),"秒")
        assert scalar("SELECT COUNT(*) FROM kb_libraries WHERE id='"+key+"'")=="0"
        assert scalar("SELECT name FROM kb_libraries WHERE id='"+other+"'")=="最终名称"
        assert scalar("SELECT name FROM kb_libraries WHERE id='"+after+"'")=="预演后新增"
        target=Lab(seed=False)
        target.agent=old.agent
        attach(target.rt,cfg,"verify")
        with target:
            assert target.rt.submit(request_of())[0]==503
            assert target.call("POST",path,submitted,code=503,source=True)["error"]["code"]=="DATABASE_READ_ONLY"
            assert target.rt.snap(hold)["run"]["status"]=="waiting_approval"
            assert not target.model.posts
            start_blocked(rt)
        if return_early:
            old_state=scalar("SELECT state FROM quality_calls ORDER BY id LIMIT 1")
            dbsql("UPDATE quality_calls SET state='failed',doc=JSON_SET(doc,'$.delivery','unknown') ORDER BY id LIMIT 1",db)
            control("restore-source","SOURCE_OUTSTANDING_CALLS")
            start_blocked(rt)
            dbsql(f"UPDATE quality_calls SET state='{old_state}',doc=JSON_REMOVE(doc,'$.delivery') ORDER BY id LIMIT 1",db)
            # 普通 HTTP 节点即使已经执行降级，也必须核清原始投递状态。
            for field in ("error_json","output_json"):
                prior=scalar(f"SELECT node_type FROM run_nodes WHERE run_id='{hold}' AND ordinal=0")
                assert prior=="start"
                dbsql(f"UPDATE run_nodes SET node_type='api',{field}=JSON_OBJECT('apiCall',JSON_OBJECT('delivery','unknown')) WHERE run_id='{hold}' AND ordinal=0",db)
                control("restore-source","SOURCE_OUTSTANDING_CALLS")
                dbsql(f"UPDATE run_nodes SET node_type='start',{field}=NULL WHERE run_id='{hold}' AND ordinal=0",db)
            control("restore-source")
            job(cfg,"activate",expect="MYSQL_TARGET_RETIRED")
            rt.start()
            assert rt.submit(request_of())[0]==202
            print("首笔写入前已退回旧端，原目标代次永久禁写。")
            return
        # 模拟后台待办先于人工操作入库。旧端仍然不能自动复活。
        job(cfg,"activate")
        target=Lab(seed=False)
        target.agent=old.agent
        attach(target.rt,cfg)
        with target:
            start_blocked(rt)
            response=target.call("POST",path,submitted,source=True)
            assert response["accepted"] and not response["duplicate"]
            reply=target.call("POST",path,submitted,source=True)
            assert reply["duplicate"]
            by_id={x["operationId"]:x for x in target.call("GET",url)["items"]}
            assert by_id["R-1"]["status"]==by_id["R-2"]["status"]=="succeeded"
            assert scalar("SELECT count(*) FROM quality_outcome_events WHERE JSON_UNQUOTE(JSON_EXTRACT(doc,'$.eventId'))='"+submitted["eventId"]+"'")=="1"
        assert job(cfg,"freeze")[-1]["businessWrite"]
        control("restore-source","MYSQL_ALREADY_WRITTEN")
        start_blocked(rt)
        print("切换后旧端保持停写，迟到和补交回执各生效一次，首写后拒绝旧库接管。")


def background_first_write():
    """上游返回已提交、结束节点尚未执行时封存。在业务端首次操作前由引擎完成旧请求。"""
    with Lab(seed=False) as old, TemporaryDirectory(prefix="mysql-recovery-") as directory:
        root=Path(directory)
        cfg=root/"mysql.json"
        db=config(cfg)
        snap=root/"final.sqlite"
        rt=old.rt
        def control(mode,err=None):
            return job(cfg,mode,snap,expect=err,MODEL_UI_LEGACY_DIR=str(rt.dir))
        job(cfg,"init")
        rt.end()
        rt.start("commit")
        request,key=model_graph("deepseek","deepseek-flash"),uid()
        first,row=rt.submit(request,key)
        assert first==202
        rid=row["runId"]
        await_value(lambda:(rt.dir/"barrier-reached").exists(),bool)
        assert len(old.model.posts)==1
        saved=rt.snap(rid)
        assert saved["run"]["status"]=="running"
        n=saved["run"]["lastSeq"]
        control("drain-source")
        rt.end(crash=True)
        control("freeze-source")
        job(cfg,"import",snap)
        job(cfg,"reconcile",snap)
        assert not job(cfg,"activate")[-1]["businessWrite"]
        check=f"SELECT status FROM runs WHERE id='{rid}'"
        assert dbsql(check,db).strip()=="running"
        target=Lab(seed=False)
        attach(target.rt,cfg)
        # 两端指向同一计数替身，排除端点变化导致的假阴性。
        target.rt.write_config(json.loads((rt.dir/"model.json").read_text()))
        with target:
            await_value(lambda:dbsql(check,db).strip(),lambda s:s=="succeeded",timeout=30)
            assert dbsql("SELECT first_business_write_ms IS NOT NULL FROM helm_write_authority",db).strip()=="1"
            count=dbsql(f"SELECT COUNT(*) FROM run_events WHERE run_id='{rid}'",db).strip()
            assert int(count)>n
            target.rt.end(crash=True)
            assert job(cfg,"freeze")[-1]["businessWrite"]
            control("restore-source","MYSQL_ALREADY_WRITTEN")
            start_blocked(rt)
            job(cfg,"activate")
            target.rt.start()
            status,original=target.rt.submit(request,key)
            assert status==200 and original["runId"]==rid
            restored=target.rt.snap(rid)
            assert restored["run"]["status"]=="succeeded" and restored["run"]["lastSeq"]==int(count)
            assert restored["takenEdges"]==["e1","e2"] and len(old.model.posts)==1 and not target.model.posts
            print("首个写入来自后台恢复，终态与事件序号",n,"→",count,"。应用中断后同键找回，外呼仍只一次。")


if __name__=="__main__":
    rehearse(True)
    rehearse(False)
    background_first_write()

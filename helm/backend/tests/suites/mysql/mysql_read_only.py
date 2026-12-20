"""012 AC-005。用仅 SELECT 的独立账号实际启动服务，逐步对照访问前后的写入、任务和外呼。"""
from contextlib import closing
from pathlib import Path
import json
import secrets
import sqlite3
import tempfile
from tests.support.mysql_support import config, dbsql, job, attach, service_snapshot
from tests.support.mysql.history import prepare, check
from tests.support.quality.quality_support import Lab


def view_config(directory,writer,db):
    name="reader_"+secrets.token_hex(6)
    key=secrets.token_hex(28)
    dbsql(f"CREATE USER '{name}'@'%' IDENTIFIED BY '{key}'; GRANT SELECT ON {db}.* TO '{name}'@'%';")
    grants=dbsql(f"SHOW GRANTS FOR '{name}'@'%'")
    assert "GRANT SELECT ON" in grants and all(k not in grants for k in ("INSERT","UPDATE","DELETE","ALTER","CREATE"))
    path=directory/"select.json"
    path.write_text(json.dumps(dict(json.loads(writer.read_text()),user=name,password=key)))
    path.chmod(0o600)
    return path


def reject(cfg,reason,role="verify"):
    lab=Lab(seed=False,jar=service_snapshot(cfg.parent))
    attach(lab.rt,cfg,role)
    try:
        try:
            lab.rt.start()
        except AssertionError:
            assert lab.rt.process.poll() not in (None,0)
            assert reason in lab.rt.log.read_text(),reason
        else:
            raise AssertionError("候选不应在此状态开放 "+reason)
    finally:
        lab.__exit__(None,None,None)


def run():
    with tempfile.TemporaryDirectory(prefix="helm-verifier-") as private:
        root=Path(private)
        writer=root/"mysql.json"
        database=config(writer)
        cfg=view_config(root,writer,database)
        def scalar(sql):
            return dbsql(sql,database).strip()
        def writes():
            return int(scalar(f"SELECT COALESCE(SUM(COUNT_WRITE),0) FROM performance_schema.table_io_waits_summary_by_table WHERE object_schema='{database}'"))
        def state():
            return [writes(),scalar("SELECT write_mode,owner_id,fence_epoch,first_business_write_ms FROM helm_write_authority"),
                    scalar("SELECT * FROM quality_jobs ORDER BY id"),scalar("SELECT COUNT(*) FROM workflows"),
                    scalar("SELECT COUNT(*) FROM kb_chunks WHERE vector IS NULL")]
        def reader():
            lab=Lab(seed=False,jar=service_snapshot(root))
            attach(lab.rt,cfg,"verify")
            return lab
        def blocked(rt,method,path,body,tag):
            status,answer=rt.api(method,path,body)
            assert status==503 and tag in answer["error"]["message"],(path,status,answer.get("error"))
        reject(cfg,"MYSQL_EMPTY")
        job(writer,"init",expect="MYSQL_DDL_INTERRUPTED",MODEL_UI_DDL_PAUSE="quality-17")
        reject(cfg,"MYSQL_SCHEMA_MISMATCH")
        job(writer,"resume-init")
        scalar("INSERT INTO helm_schema_history VALUES('future-verifier',UNHEX(SHA2('next',256)),'applied',0,1,1)")
        reject(cfg,"MYSQL_SCHEMA_MISMATCH")
        scalar("DELETE FROM helm_schema_history WHERE migration_id='future-verifier'")
        reject(writer,"MYSQL_FROZEN","serving")
        before=state()
        assert before[3]=="0" and before[0]>0
        with reader() as lab:
            rt=lab.rt
            h=rt.api("GET","/health")[1]
            assert h["readReady"] and not h["writeReady"]
            for path in ("/workflows?kind=general","/catalog/workflows/items?kind=general"):
                blocked(rt,"GET",path,None,"内置通用工作流")
            blocked(rt,"POST","/agents/template",{},"公共模板")
            assert rt.api("GET","/workflows?kind=agentTemplate")[1]["items"]==[]
            assert rt.api("GET","/catalog/workflows/items?snapshot=start&page=201")[1]["total"]==0
        assert state()==before
        print("空库、过新、半迁移及冻结写角色均未启动。空工作区只读核验未创建通用图或模板。",flush=True)
        source=root/"fixture.sqlite"
        data=prepare(source)
        with closing(sqlite3.connect(source)) as src,src:
            src.execute("UPDATE kb_chunks SET vector=NULL,vector_model=NULL")
            # 让调度器存在真实可领取记录，以免无任务造成假阳性。
            assert src.execute("UPDATE quality_jobs SET state='ready', doc=json_set(doc,'$.status','ready')").rowcount>0
        job(writer,"import",source)
        job(writer,"reconcile",source)
        before=state()
        assert before[4]!="0" and "ready" in before[2]
        with reader() as lab:
            rt=lab.rt
            check(rt.api,data)
            blocked(rt,"POST","/knowledge-bases/"+data["library"]+"/search",{"query":"退款"},"向量")
            for path in ("/runs","/agents","/mcp/servers","/functions","/http-apis"):
                blocked(rt,"POST",path,{},"只读")
            key=rt.api("GET","/catalog/workflows/items?snapshot=start&page=201")[1]["snapshot"]
            assert rt.api("GET","/catalog/workflows/items?page=1&snapshot="+key)[0]==200
            assert not lab.model.posts and not lab.model.writes and not lab.model.reads
        assert state()==before
        assert not job(writer,"rollback-check")[-1]["businessWrite"]
        job(writer,"activate")
        primary=Lab(seed=False,jar=service_snapshot(root))
        attach(primary.rt,writer)
        with primary:
            reject(writer,"MYSQL_WRITER_BUSY","serving")
            with reader() as lab:
                assert lab.rt.api("GET","/health")[1]["writeReady"] is False
        print("SELECT 账号可查历史及分页。写计数、所有者、任务、图与缺失向量均未变，外呼为零。第二写实例拒绝，读候选仍可核验。")


if __name__=="__main__":
    run()

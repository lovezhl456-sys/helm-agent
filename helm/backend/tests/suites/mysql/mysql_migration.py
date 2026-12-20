"""012 迁移、接管与恢复。仅向 mysql_support 新建的容器写入。"""
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
from tests.support.mysql_support import config, dbsql, job, attach
from tests.support.mysql.history import prepare, check, long_request
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.runtime_support import request_of


def snapshot_variant(source, path, sql):
    shutil.copyfile(source, path)
    with closing(sqlite3.connect(path)) as con:
        con.executescript(sql)
        con.commit()
    return path


def schema(cfg, database):
    def query(sql):
        return dbsql(sql,database).strip()
    job(cfg, "check", expect="MYSQL_EMPTY")
    for action, point in [("init","history"),("resume-init","core-4"),("resume-init","quality-17")]:
        job(cfg, action, expect="MYSQL_DDL_INTERRUPTED", MODEL_UI_DDL_PAUSE=point)
        job(cfg, "check", expect="MYSQL_SCHEMA_MISMATCH")
    assert job(cfg,"resume-init")[-1]["tables"] == 82
    job(cfg, "init", expect="MYSQL_NOT_EMPTY")
    policy=cfg.with_name("other.json")
    policy.write_text(json.dumps({**json.loads(cfg.read_text()),"generation":"unexpected-target"}))
    policy.chmod(0o600)
    job(policy,"check",expect="MYSQL_GENERATION_MISMATCH")
    # 仅在无业务数据的临时库构造上一增量，保留其全部结构和校验和，再升级到本轮。
    tables=["helm_handoffs","team_tasks","team_audit","team_settings","team_members","resource_evidence","mcp_server_versions"]
    query("DROP TABLE "+",".join(tables)+";DELETE FROM helm_schema_history WHERE migration_id IN ('014-operations','structure-014-operations','015-handoff','structure-015-handoff');")
    import re,hashlib
    names=query("SHOW TABLES").splitlines()
    creates=query("".join("SHOW CREATE TABLE "+t+";" for t in names))
    split=re.split(r"(?m)^([a-z0-9_]+)\t(?=CREATE TABLE)",creates)
    by_name=dict(zip(split[1::2],split[2::2]))
    digest=hashlib.sha256()
    for name in sorted(names):
        clean=re.sub(r" AUTO_INCREMENT=\d+","",by_name[name].rstrip("\n"))
        digest.update(clean.encode()+b"\0")
    query("INSERT INTO helm_schema_history VALUES('structure-013-guard',UNHEX('"+digest.hexdigest()+"'),'applied',0,1,1)")
    job(cfg,"upgrade",expect="MYSQL_DDL_INTERRUPTED",MODEL_UI_DDL_PAUSE="014-operations-2")
    assert job(cfg,"resume-upgrade")[-1]["tables"]==82
    assert query("SELECT COUNT(*) FROM helm_schema_history WHERE migration_state!='applied'")=="0"
    query("INSERT INTO helm_schema_history VALUES('future-version',UNHEX(SHA2('future',256)),'applied',1,1,1)")
    job(cfg,"check",expect="MYSQL_SCHEMA_MISMATCH")
    query("UPDATE helm_schema_history SET migration_id='structure-unreleased' WHERE migration_id='future-version'")
    job(cfg,"check",expect="MYSQL_SCHEMA_MISMATCH")
    query("DELETE FROM helm_schema_history WHERE migration_id='structure-unreleased'")
    print("DDL 台账、已提交未登记、原 75 表增量升级、空库、错误代次和过新版本均符合预期。")


def variations(cfg, source, private):
    cases=[
        ("PRAGMA user_version=9","SOURCE_INVALID"),
        ("ALTER TABLE runs ADD COLUMN untracked TEXT","SOURCE_TABLE_MISMATCH"),
        ("DROP INDEX degraded_events_by_run; CREATE INDEX degraded_events_by_run ON run_events(run_id,node_id) WHERE kind='NODE.DEGRADED'","SOURCE_INDEX_MISMATCH"),
        ("CREATE TABLE untracked(id TEXT PRIMARY KEY)","SOURCE_UNKNOWN_OBJECT"),
        ("CREATE TABLE sqliteCustomers(id TEXT PRIMARY KEY); INSERT INTO sqliteCustomers VALUES('business')","SOURCE_UNKNOWN_OBJECT"),
    ]
    for i,(sql,code) in enumerate(cases):
        src=snapshot_variant(source, private/f"negative-{i}.sqlite", sql)
        job(cfg,"import",src,expect=code)
        job(cfg,"activate",expect="MYSQL_IMPORT_INCOMPLETE")


def migrate(cfg,database,source):
    def query(sql):
        return dbsql(sql,database).strip()
    secure=cfg.parent/"credential-versions"
    for where in ("beforeCommit","afterCommit","vault"):
        code={"beforeCommit":"IMPORT_BEFORE_COMMIT","afterCommit":"IMPORT_AFTER_COMMIT","vault":"IMPORT_VAULT_WRITTEN"}[where]
        job(cfg,"import",source,expect=code,MODEL_UI_IMPORT_PHASE=where)
        job(cfg,"activate",expect="MYSQL_IMPORT_INCOMPLETE")
        if where=="beforeCommit":
            assert query("SELECT count(*) FROM workflows")=="0"
            assert query("SELECT count(*) FROM helm_import_batches")=="0"
        if where=="afterCommit":
            assert query("SELECT count(*) FROM helm_import_batches")=="1"
    assert len(list(secure.iterdir()))==1
    first=next(secure.iterdir())
    report=job(cfg,"import",source)[-2]
    assert report["verified"] and report["tables"]==64
    assert query("SELECT COUNT(DISTINCT source_table) FROM helm_import_batches")=="64"
    assert int(query("SELECT COUNT(*) FROM helm_import_batches WHERE row_count=0"))>0
    query("DELETE FROM helm_import_batches WHERE row_count=0 ORDER BY source_table LIMIT 1")
    job(cfg,"reconcile",source,expect="IMPORT_MISSING_BATCH")
    job(cfg,"activate",expect="MYSQL_IMPORT_INCOMPLETE")
    assert job(cfg,"import",source)[-2]==report
    query("UPDATE helm_import_batches SET cursor_after=JSON_OBJECT('rank',99) WHERE source_table='workflows'")
    job(cfg,"reconcile",source,expect="IMPORT_CHANGED_BATCH")
    job(cfg,"activate",expect="MYSQL_IMPORT_INCOMPLETE")
    query("UPDATE helm_import_batches SET cursor_after=JSON_OBJECT('rank',row_count) WHERE source_table='workflows'")
    assert job(cfg,"reconcile",source)[-2]==report
    initial=set(secure.iterdir())
    assert first in initial
    assert job(cfg,"import",source)[-2]==report
    assert job(cfg,"reconcile",source)[-2]==report
    assert initial==set(secure.iterdir())
    omitted=cfg.parent/"no-volume"
    job(cfg,"check",expect="CREDENTIAL_UNAVAILABLE",MODEL_UI_VAULT_DIR=str(omitted))
    other=cfg.parent/"wrong-key"
    other.write_text("f"*64)
    job(cfg,"activate",expect="CREDENTIAL_UNAVAILABLE",MODEL_UI_VAULT_KEY_FILE=str(other))
    assert len(initial)==int(query("SELECT count(*) FROM (SELECT bearer_ref FROM mcp_server_versions UNION SELECT bearer_ref FROM mcp_servers UNION SELECT secret_ref FROM http_asset_credentials) x WHERE bearer_ref IS NOT NULL"))
    assert query("SELECT SUM(legacy_rowid<0),SUM(legacy_rowid=0) FROM taken_edges")=="1\t1"
    assert query("SELECT MAX(CHAR_LENGTH(edge_id_raw)) FROM taken_edges")=="192"
    assert query("SELECT COUNT(*) FROM catalog_category_paths WHERE depth=0")=="1"
    assert query("SELECT COUNT(*) FROM kb_chunk_tag_links")=="1"
    # 既有键内容不等、等量漏增各试一次，复验拒绝后保留原检查点。
    query("UPDATE workflows SET name=concat(name,'!') ORDER BY id LIMIT 1")
    job(cfg,"reconcile",source,expect="IMPORT_FIELD workflows.name")
    job(cfg,"activate",expect="MYSQL_IMPORT_INCOMPLETE")
    query("UPDATE workflows SET name=left(name,char_length(name)-1) ORDER BY id LIMIT 1")
    key=query("SELECT scope_key FROM agent_scoped_sessions WHERE scope_key LIKE 'debug:%' LIMIT 1")
    assert key.startswith("debug:") and len(key)==42
    query(f"UPDATE agent_scoped_sessions SET scope_key='qa-replaced' WHERE scope_key='{key}'")
    job(cfg,"reconcile",source,expect="IMPORT_MISSING agent_scoped_sessions")
    query(f"UPDATE agent_scoped_sessions SET scope_key='{key}' WHERE scope_key='qa-replaced'")
    assert job(cfg,"import",source)[-2]==report
    job(cfg,"rollback-check")
    print("同快照跨中断恢复、重提、空表、密钥版本、漏增及同键异值通过。",report["rows"],"行",report["batches"],"批")


def verify(cfg, evidence):
    lab=Lab(seed=False)
    rt=lab.rt
    attach(rt,cfg,"verify")
    with lab:
        check(rt.api,evidence)
        assert rt.submit(request_of())[0]==503
        assert not rt.api("GET","/health")[1]["writeReady"]
        assert not lab.model.posts
    assert not job(cfg,"rollback-check")[-1]["businessWrite"]


def serve(cfg, evidence):
    job(cfg,"activate")
    lab=Lab(seed=False)
    attach(lab.rt,cfg)
    with lab:
        rt=lab.rt
        job(cfg,"activate",expect="MYSQL_WRITER_BUSY")
        check(rt.api,evidence)
        r=long_request()
        key=uid()
        code,out=rt.submit(r,key)
        assert code==202,(code,out)
        run=out["runId"]
        result=rt.wait(run)
        assert result["run"]["status"]=="succeeded"
        assert result["takenEdges"]==[e["id"] for e in r["graph"]["edges"]]
        assert rt.api("GET","/runs/"+run+"/timeline")[0]==200
        assert rt.api("GET","/runs/"+run+"/nodes/"+"N"*191+"1")[0]==200
        rt.end(crash=True)
        rt.start()
        check(rt.api,evidence)
        assert rt.submit(r,key)[1]["runId"]==run
    assert job(cfg,"freeze")[-1]["businessWrite"]
    job(cfg,"rollback-check",expect="MYSQL_ALREADY_WRITTEN")
    job(cfg,"activate")
    lab=Lab(seed=False)
    attach(lab.rt,cfg)
    with lab:
        assert lab.rt.submit(r,key)[1]["runId"]==run
        check(lab.rt.api,evidence)
    print("写权争用、新写标记、原幂等键、首写后阻断旧库回退及前向恢复通过。")


def main():
    with tempfile.TemporaryDirectory(prefix="helm-mysql-") as private:
        root=Path(private)
        cfg=root/"mysql.json"
        database=config(cfg)
        source=root/"snapshot.sqlite"
        evidence=prepare(source)
        schema(cfg,database)
        variations(cfg,source,root)
        migrate(cfg,database,source)
        verify(cfg,evidence)
        serve(cfg,evidence)


if __name__=="__main__":
    main()

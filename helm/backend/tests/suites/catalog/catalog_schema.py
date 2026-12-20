"""核对临时 SQLite 的增量与 MySQL 设计清单。只读结构，不连接生产服务。"""
import json
import re
import sqlite3
from contextlib import closing
from tests.paths import BACKEND as ROOT
from tests.support.quality.quality_support import Lab

tables=ROOT/"specs/012-helm-platform-migration/tables"
original=json.loads((tables/"source-inventory.json").read_text())["tables"]
delta={
    "catalog_categories":["id","kind","parent_id","name","revision"],
    "catalog_bindings":["kind","resource_id","category_id"],
    "kb_scenes":["id","name","revision"],
    "kb_library_scenes":["library_id","scene_id"],
    "agent_expired_turns":["id","session_id"],
    "mcp_server_versions":["server_id","revision","endpoint","bearer"],
    "resource_evidence":["id","kind","resource_id","revision","environment","method","success","result","created_ms"],
    "kb_submissions":["id","library_id","request_hash","receipt"],
}
def check():
    with Lab(seed=False) as lab:
        with closing(sqlite3.connect(lab.rt.dir/"workflows.sqlite3")) as db:
            names={r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            assert names==set(original)|set(delta),(names-set(original)-set(delta),set(original)-names, set(delta)-names)
            for name in sorted(names):
                actual=[r[1] for r in db.execute("SELECT * FROM pragma_table_info(?)",(name,))]
                assert actual==(delta.get(name) or original[name]["columns"]),(name,actual)
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
    target=[]
    for file in ("core.sql","quality.sql","platform.sql","013-guard.sql","014-operations.sql","015-handoff.sql"):
        ddl=(tables/file).read_text()
        target.extend(re.findall(r"(?m)^CREATE TABLE `?(\w+)",ddl))
    assert len(set(target))==len(target)==82
    expected=(names-{"catalog_bindings"})|{"catalog_resources","catalog_workflow_traits","catalog_category_paths"}
    assert expected<=set(target),expected-set(target)
    print(f"SQLite {len(original)}+{len(delta)} 张表字段核对通过，MySQL {len(target)} 个不同目标表名，未执行 MySQL DDL。")

if __name__=="__main__":
    check()

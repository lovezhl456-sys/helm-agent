"""仅从新建的隔离库生成 011 / 012 同源规模样本，拒绝覆盖已有文件。"""
import hashlib
import os
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

from tests.support.catalog.catalog_picker_fixture import populate
from tests.support.quality.quality_support import Lab


def snapshot(runtime,path):
    path=Path(path).resolve()
    runtime.end()
    os.close(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600))
    with closing(sqlite3.connect(runtime.dir/"workflows.sqlite3")) as db,closing(sqlite3.connect(path)) as snapshot:
        db.backup(snapshot)
        snapshot.execute("PRAGMA journal_mode=DELETE")
        assert snapshot.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        assert not snapshot.execute("PRAGMA foreign_key_check").fetchone()
        for key in ["agents","functions","kb_libraries","kb_chunks"]:
            assert snapshot.execute("SELECT count(*) FROM "+key).fetchone()[0]==12037
        assert snapshot.execute("SELECT count(*) FROM workflows WHERE name LIKE '工作流%'").fetchone()[0]==12037
        assert snapshot.execute("SELECT count(*) FROM kb_chunks WHERE kind='faq'").fetchone()[0]==6000
        assert snapshot.execute("SELECT count(*) FROM catalog_categories WHERE kind='functions'").fetchone()[0]==10001

def export(path):
    path=Path(path).resolve()
    with Lab(seed=False) as lab:
        populate(lab.rt)
        snapshot(lab.rt,path)
    print("标准快照已生成 · 四类各 12,037 条，6,000 FAQ + 6,037 表格行，10,001 分类。")
    with path.open("rb") as f:print("SHA-256",hashlib.file_digest(f,"sha256").hexdigest())


if __name__=="__main__":export(sys.argv[1])

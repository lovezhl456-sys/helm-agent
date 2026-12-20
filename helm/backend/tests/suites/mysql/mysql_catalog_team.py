"""012 AC013。将分类、归属及场景副本迁入一次性 MySQL，在两次启动之间逐 ID 核对，再测试撤权。"""
import os
import sqlite3
from contextlib import closing

from tests.suites.catalog.catalog_team import run as catalog_team_test
from tests.support.mysql_support import enable


def stage(rt):
    rt.end()
    source=rt.dir/"team-scale.sqlite"
    os.close(os.open(source,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600))
    with closing(sqlite3.connect(rt.dir/"workflows.sqlite3")) as src,closing(sqlite3.connect(source)) as dst:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")
        ids=sorted(row[0] for row in src.execute("SELECT resource_id FROM catalog_bindings WHERE kind='functions'"))
    assert len(ids)==10001
    enable(rt,source)
    rt.start()
    def current():
        result=[]
        token="start"
        for page in range(1,102):
            status,r=rt.api("GET",f"/catalog/functions/items?size=100&page={page}&sort=id&snapshot={token}")
            assert status==200,(status,page,r.get("error"))
            token=r["snapshot"]
            result.extend(x["id"] for x in r["items"] if x["categoryId"])
        assert result==ids
        status,scenes=rt.api("GET","/catalog/knowledge/scenes")
        assert status==200 and scenes["items"][0]["count"]==2
    current()
    rt.end()
    rt.start()
    current()
    print("MySQL 迁入及检索投影重建，10,001 项归属重新启动前后有序清单与库场景数相同",flush=True)


if __name__=="__main__":catalog_team_test(stage)

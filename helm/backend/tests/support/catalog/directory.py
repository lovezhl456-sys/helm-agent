"""构造稳定排序的分类和函数条目。"""
from tests.support.identity import uid
import sqlite3
from contextlib import closing


def seed_directory(runtime):
    assert runtime.port not in (8080,8794)
    with closing(sqlite3.connect(runtime.dir/"workflows.sqlite3")) as c:
        c.executemany("INSERT INTO functions VALUES(?,?,1,'{}',0)",[(f'10000000-0000-4000-8000-{i:012d}',f"函数{i:05d}") for i in range(1,12038)])
        c.executemany("INSERT INTO catalog_categories(id,kind,name) VALUES(?,'functions',?)",[(uid(),f"分类{i:05d}") for i in range(1,10002)])
        c.commit()

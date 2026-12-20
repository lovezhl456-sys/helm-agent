"""同一组断言只读本轮的临时库。过期测试只调整已停止的临时实例的一条原运行。"""
import json
import sqlite3
from contextlib import closing
from uuid import UUID


def mysql(rt, sql):
    from tests.support.mysql_support import dbsql
    assert rt.mydb.startswith("qa_") and rt.port not in (8080, 18080)
    return dbsql(sql, rt.mydb).splitlines()


def documents(rt):
    if getattr(rt,"mydb",None):
        lines=mysql(rt,"SELECT HEX(doc) FROM quality_commands WHERE id LIKE 'mcp:v1:%' ORDER BY id")
        return [json.loads(bytes.fromhex(line)) for line in lines]
    rows=rt.sql("SELECT doc FROM quality_commands WHERE id LIKE 'mcp:v1:%' ORDER BY id")
    return [json.loads(row[0]) for row in rows]


def release(lab,key):
    if getattr(lab.rt,"mydb",None):
        row=mysql(lab.rt,"SELECT HEX(doc) FROM quality_releases WHERE id=CONVERT(0x"
                  +key.encode().hex()+" USING utf8mb4)")
        assert len(row)==1
        return json.loads(bytes.fromhex(row[0]))
    return json.loads(lab.sql("SELECT doc FROM quality_releases WHERE id=?", (key,))[0][0])


def expire(rt, original):
    assert rt.process is None and str(UUID(original))==original
    if getattr(rt,"mydb",None):
        assert mysql(rt,"UPDATE runs SET terminal_ms=terminal_ms-8*86400000 WHERE id='"
                     +original+"'; SELECT ROW_COUNT()")==["1"]
    else:
        with closing(sqlite3.connect(rt.dir / "workflows.sqlite3")) as db:
            db.execute("UPDATE runs SET terminal_ms=terminal_ms-8*86400000 WHERE id=?", (original,))
            db.commit()

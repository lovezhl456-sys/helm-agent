"""四类侧栏计数回归。默认新建临时 SQLite，--mysql 只连接本进程的临时 MySQL。"""
import argparse
import sqlite3
from contextlib import closing, nullcontext
from urllib.parse import urlencode

from tests.support.agent_workspace import graph
from tests.support.catalog.directory import seed_directory
from tests.support.functions import DRAFT
from tests.support.mysql_support import dbsql, temporary_mysql
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.team import Member, enable


def run(mysql):
    with (temporary_mysql() if mysql else nullcontext()), Lab(seed=False) as lab:
        rt = lab.rt
        assert rt.port not in (8080, 8794)
        local = Member(rt)
        if not mysql:
            seed_directory(rt)

        def tree(actor, **params):
            return actor.call("GET", base + "/categories?" + urlencode(dict(counts="true", **params)))

        def group(name, parent=""):
            return local.call("POST", base + "/categories", dict(name=name, parentId=parent), 201)["id"]

        def resource(name, category):
            data = {
                "agents": dict(id=uid(), config={"name": name, "persona": "核对信息"}),
                "workflows": dict(graph=graph(name, "已核对")),
                "functions": dict(id=uid(), draft={**DRAFT, "name": name}),
                "knowledge": dict(name=name),
            }[kind]
            if category:
                data["categoryId"] = category
            path = "/knowledge-bases" if kind == "knowledge" else "/" + kind
            return local.call("POST", path, data, 201)["id"]

        def expect(actor, expected, editable=True):
            data = tree(actor, q="侧栏")
            rows = {r["name"]: (r["directCount"], r["resourceCount"]) for r in data["items"]}
            assert rows == expected, (kind, rows, expected)
            assert data["canEdit"] is editable
            assert data["totalCount"] == actor.call("GET", base + "/items")["total"]
            assert data["uncategorizedCount"] == actor.call("GET", base + "/items?category=none")["total"]
            for r in data["items"]:
                count = actor.call("GET", base + "/items?category=" + r["id"])["total"]
                assert count == r["resourceCount"], (kind, r["path"], count)
            return data

        for kind in ("agents", "workflows", "knowledge", "functions"):
            base = "/catalog/" + kind
            local.call("GET", base + "/categories?counts=invalid", status=400)
            initial = expect(local, {})
            parent = group("侧栏-A")
            child = group("侧栏-B", parent)
            leaf = group("侧栏-C", child)
            empty = group("侧栏-D")
            ids = [resource(kind + str(i), category)
                   for i, category in enumerate([parent, child, leaf, leaf, ""])]
            # 模拟旧投影中残留的关联，物理行仍存在也不能重新算进可用资源。
            if kind == "workflows":
                deleted = resource("已删除工作流", leaf)
                local.call("DELETE", "/workflows/" + deleted, {"revision": 1})
                if mysql:
                    dbsql(f"UPDATE catalog_resources SET category_id='{leaf}' "
                          f"WHERE resource_kind='workflow' AND resource_id='{deleted}'", rt.mydb)
                else:
                    with closing(sqlite3.connect(rt.dir / "workflows.sqlite3")) as db:
                        db.executemany("INSERT INTO catalog_bindings VALUES('workflows',?,?)",
                                       [(deleted, leaf), (uid(), leaf)])
                        db.commit()
            data = expect(local, {"侧栏-A": (1, 4), "侧栏-B": (1, 3), "侧栏-C": (2, 2), "侧栏-D": (0, 0)})
            assert data["totalCount"] == initial["totalCount"] + 5
            assert data["uncategorizedCount"] == initial["uncategorizedCount"] + 1
            assert tree(local, parentId=child)["items"][0]["path"] == "侧栏-A / 侧栏-B / 侧栏-C"
            assert tree(local, q="侧栏", page=2, size=1)["items"][0]["resourceCount"] == 3
            assert tree(local, q="没有匹配的分类")["totalCount"] == data["totalCount"]
            legacy = local.call("GET", base + "/categories?" + urlencode({"q": "侧栏-C"}))
            assert legacy["items"][0]["directCount"] == 2 and "resourceCount" not in legacy["items"][0]
            assert "totalCount" not in legacy and "canEdit" not in legacy
            info = local.call("GET", base + "/categories/" + child)
            assert info["resourceCount"] == 3
            local.call("PUT", base + "/categories/" + child, {
                "revision": info["revision"], "impactKey": info["impactKey"], "name": info["name"], "parentId": empty,
            })
            expect(local, {"侧栏-A": (1, 1), "侧栏-B": (1, 3), "侧栏-C": (2, 2), "侧栏-D": (0, 3)})

        # 函数目录最后执行。只授权一个直属和一个未分类资源，不能按其余资源推断总数。
        if not mysql:
            page = tree(local, q="分类", page=201, size=50)
            assert not page["more"] and [r["name"] for r in page["items"]] == ["分类10001"]
        owner = Member(rt, enable(rt))

        def member(name, grants):
            issued = owner.call("POST", "/team/members", {
                "name": name, "active": True, "actions": ["view", "edit"], "resources": {"functions": grants}
            }, 201)
            return Member(rt, issued["accessKey"])

        limited = member("受限编排", [ids[2], ids[4]])
        small = expect(limited, {"侧栏-A": (0, 0), "侧栏-B": (0, 1), "侧栏-C": (1, 1), "侧栏-D": (0, 1)}, False)
        assert (small["totalCount"], small["uncategorizedCount"]) == (2, 1)
        limited.call("POST", base + "/categories", {"name": "无权创建"}, 403)
        full = tree(member("全部编排", ["*"]), q="侧栏")
        assert full["canEdit"] and full["totalCount"] == data["totalCount"]
        print("四类分类路径、计数、移动、软删、旧接口兼容、团队可见范围通过。")


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--mysql", action="store_true")
    run(args.parse_args().mysql)

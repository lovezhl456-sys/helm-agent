"""011 AC-004 / 016。多个实际团队会话，独立临时数据库，验证深页、勾选、二次提交和撤权。"""
import sqlite3
from contextlib import closing
from urllib.parse import urlencode
from tests.support.catalog.directory import seed_directory
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.team import Member, enable
from tests.support.catalog.team_keys import key


def run(prepare_database=None):
    with Lab(seed=False) as lab:
        rt=lab.rt
        seed_directory(rt)
        root=uid()
        with closing(sqlite3.connect(rt.dir/"workflows.sqlite3")) as c:
            c.execute("INSERT INTO catalog_categories(id,kind,name) VALUES(?,'functions','原始分类')",(root,))
            c.executemany("INSERT INTO catalog_bindings(kind,resource_id,category_id) VALUES('functions',?,?)",
                          ((key(n),root) for n in range(1,10002)))
            c.commit()
        a,b=[rt.api("POST","/knowledge-bases",{"name":name})[1]["id"] for name in ["公开库","受限库"]]
        scene=rt.api("POST","/catalog/knowledge/scenes",{"name":"门店"})[1]["id"]
        for lib in [a,b]:
            assert rt.api("PUT","/catalog/knowledge/items/"+lib+"/scenes",{"scenes":[scene],"expected":[]})[0]==200
        if prepare_database:prepare_database(rt)
        owner=Member(rt,enable(rt))
        def add(name,grants,actions):
            entry=dict(name=name,active=True,resources=grants,actions=actions)
            issued=owner.call("POST","/team/members",entry,201)
            return Member(rt,issued["accessKey"]),issued["accessKey"],dict(entry,id=issued["id"],revision=issued["revision"])
        limited={"functions":[key(n) for n in range(1,10)],"knowledge":[a]}
        editor,secret,account=add("门店管理",{"functions":["*"],"knowledge":["*"]},["view","edit"])
        ally,_,_=add("门店编排",limited,["view","edit"])
        viewer,_,_=add("门店观察",limited,["view"])
        api="/catalog/functions"
        query=dict(category=root,page=201,sort="id",size=50)
        def find(user,token="start",status=200):
            return user.call("GET",api+"/items?"+urlencode(dict(query,snapshot=token)),status=status)
        deep=find(editor)
        assert deep["total"]==10001 and deep["page"]==201 and [r["id"] for r in deep["items"]]==[key(10001)]
        shared=find(ally)
        assert shared["page"]==1 and shared["total"]==9 and [row["id"] for row in shared["items"]]==limited["functions"]
        assert find(ally,deep["snapshot"],409)["error"]["code"]=="PAGE_EXPIRED"
        counts=ally.call("GET",api+"/categories?"+urlencode({"q":"原始"}))["items"][0]
        assert counts["directCount"]==9
        detail=ally.call("GET",api+"/categories/"+root)
        assert detail["resourceCount"]==detail["directCount"]==9
        assert ally.call("GET","/catalog/knowledge/scenes")["items"][0]["count"]==1
        assert ally.call("GET","/catalog/knowledge/items?ids="+a+","+b)["total"]==1
        ally.call("PUT","/catalog/knowledge/items/"+b+"/scenes",{"scenes":[],"expected":[scene]},403)
        body={"categoryId":"","items":[{"id":key(1),"expected":root},{"id":key(10001),"expected":root}]}
        viewer.call("POST",api+"/assign",body,403)
        ally.call("POST",api+"/assign",body,403)
        assert find(ally)["total"]==9
        editor.call("POST",api+"/assign",dict(body,items=body["items"][-1:]))
        # 同一快照顺序不拼接新成员，刷新才重新计算分类与页数。
        assert find(editor,deep["snapshot"])["page"]==201
        now=find(editor)
        assert now["page"]==200 and now["total"]==10000 and now["items"][-1]["id"]==key(10000)
        owner.call("PUT","/team/members/"+account["id"],dict(account,resources=limited))
        find(editor,now["snapshot"],401)
        editor=Member(rt,secret)
        assert find(editor,now["snapshot"],409)["error"]["code"]=="PAGE_EXPIRED"
        assert find(editor)["total"]==9
        editor.call("GET","/functions/"+key(10000),status=403)
        editor.call("POST",api+"/assign",body,403)
        assert find(editor)["total"]==9
        print("撤权令旧会话和快照失效，深页 201→200、受限重开 9 项，分类/场景/选中项过滤与混合越权整批回滚通过。")


if __name__=="__main__":run()

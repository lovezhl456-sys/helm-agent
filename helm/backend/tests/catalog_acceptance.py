"""在临时工作区验证四棵树、管理场景、乐观并发与稳定深页。"""
from quality_support import Lab, uid
from urllib.parse import urlencode
import sqlite3
from contextlib import closing


def seed_directory(runtime):
    assert runtime.port not in (8080,8794)
    with closing(sqlite3.connect(runtime.dir/"workflows.sqlite3")) as c:
        c.executemany("INSERT INTO functions VALUES(?,?,1,'{}',0)",[(f'10000000-0000-4000-8000-{i:012d}',f"函数{i:05d}") for i in range(1,12038)])
        c.executemany("INSERT INTO catalog_categories(id,kind,name) VALUES(?,'functions',?)",[(uid(),f"分类{i:05d}") for i in range(1,10002)])
        c.commit()


def main():
    with Lab(seed=False) as lab:
        def api(method,path,d=None,status=200):
            code,value=lab.rt.api(method,"/catalog/"+kind+path,d)
            assert status==code,(path,code,str(value)[:320])
            return value
        def items(**q):
            return api("GET","/items?"+urlencode(q))
        aid=lab.new_agent({"name":"退 50% A_B","persona":"核对订单"})
        lib=lab.rt.api("POST","/knowledge-bases",{"name":"售后","tags":["专用"]})[1]
        for kind in ("agents","workflows","knowledge","functions"):
            parent=api("POST","/categories",{"name":"运营"},201)
            child=api("POST","/categories",{"name":"Test","parentId":parent["id"]},201)
            api("POST","/categories",{"name":" TEST ","parentId":parent["id"]},409)
            api("PUT","/categories/"+parent["id"],{"revision":1,"name":"运营","parentId":child["id"]},409)
            api("DELETE","/categories/"+parent["id"],{"revision":1},409)
            assert api("GET","/categories?q=test")["items"][0]["path"]=="运营 / Test"
            if kind=="agents":
                assert items(q="50%")["total"]==items(q="A_B")["total"]==1
                data={"items":[{"id":aid,"expected":""}],"categoryId":child["id"]}
                api("POST","/assign",data)
                assert items(category=parent["id"])["total"]==1 and not items(category="none")["total"]
                api("DELETE","/categories/"+child["id"],{"revision":1},409)
                api("PUT","/categories/"+child["id"],{"name":"新名称","revision":1})
                assert items(category=parent["id"])["total"]==0
                assert items(q=aid.upper())["items"][0]["path"]=="新名称"
                api("POST","/assign",{"items":[{"id":aid,"expected":child["id"]}],"categoryId":""})
                assert lab.rt.api("GET","/agents/"+aid)[1]["revision"]==1
            if kind=="workflows":
                main_flow=next(w for w in items(type="agent")["items"] if w.get("agentId")==aid)
                assert items(exclude=main_flow["id"],type="agent")["total"]==0
            if kind=="knowledge":
                names=[api("POST","/scenes",{"name":n},201) for n in ["客服","退款"]]
                ls=[n["id"] for n in names]
                api("PUT","/items/"+lib["id"]+"/scenes",{"scenes":ls,"expected":[]})
                assert items(q="专用",scene=",".join(ls))["total"]==1
                assert items(tag="专用",q="售后",scene=ls[0])["total"]==1 and not items(tag="专")["total"]
                assert not items(scene="none")["total"]
                api("DELETE","/scenes/"+ls[0],{"revision":1},409)
                assert lab.rt.api("GET","/knowledge-bases/"+lib["id"])[1]["revision"]==1
                api("PUT","/items/"+lib["id"]+"/scenes",{"scenes":[],"expected":ls})
                api("DELETE","/scenes/"+ls[0],{"revision":1})
            api("DELETE","/categories/"+child["id"],{"revision":2 if kind=="agents" else 1})
            api("DELETE","/categories/"+parent["id"],{"revision":1})
        seed_directory(lab.rt)
        assert api("GET","/categories?"+urlencode(dict(q="分类10001",browse="all")))["items"][0]["name"]=="分类10001"
        assert items(page=201,size=50,sort="id")["items"][0]["name"]=="函数10001"
        assert len(items(page=241)["items"])==37 and items(q="10001")["total"]==1
        ids=[r["id"] for i in range(1,122) for r in items(size=100,page=i)["items"]]
        assert len(set(ids))==len(ids)==12037
        api("GET","/items?page=-1",None,400)
        snap=items(snapshot="start",sort="id")
        with closing(sqlite3.connect(lab.rt.dir/"workflows.sqlite3")) as c:
            c.execute("INSERT INTO functions VALUES(?,?,1,'{}',0)",("00000000-0000-4000-8000-000000000001","新增"))
            c.commit()
            assert items(snapshot=snap["snapshot"],sort="id",page=201)["items"][0]["name"]=="函数10001"
            c.execute("DELETE FROM functions WHERE name='函数12037'")
            c.commit()
        api("GET","/items?sort=id&snapshot="+snap["snapshot"],None,409)
        print("四类分类、父子移动、防循环、归属、选库场景、12,037 函数深页与完整遍历通过。")


if __name__=="__main__":
    main()

"""011 目录创建、深树定位、移动预览、冲突和归类完整性。所有改动仅写入 Lab 临时库。"""
import sqlite3
from contextlib import closing
from urllib.parse import urlencode

from tests.support.agent_workspace import graph
from tests.support.functions import DRAFT
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab


def cases(lab,populate_wide=None):
    def api(method, path, data=None, expect=200, key=None):
        status, obj=lab.rt.api(method,path,data,key)
        assert status==expect, (method,path,status,expect,str(obj)[:240])
        return obj

    def create(name, category="", expect=201):
        data={"agents":dict(id=uid(),config={"name":name,"persona":"请核对事实"}),
              "workflows":dict(graph=graph(name,"答复")),
              "knowledge":dict(name=name,tags=["客服"]),
              "functions":dict(id=uid(),draft={**DRAFT,"name":name})}[kind]
        if category:data["categoryId"]=category
        path="knowledge-bases" if kind=="knowledge" else kind
        return api("POST","/"+path,data,expect,uid())

    def group(name, parent=""):
        return api("POST",base+"/categories",dict(name=name,parentId=parent),201)["id"]

    def members(**q):
        return api("GET",base+"/items?"+urlencode(q))

    def detail(category):
        return api("GET",base+"/categories/"+category)

    other=None
    for kind in ("agents","workflows","knowledge","functions"):
        base="/catalog/"+kind
        a=group("客服")
        b=group("售后",a)
        c=group("换货",b)
        d=group("平台")
        prefix="换货"+kind+"验收"
        rows=[create(prefix+str(i),cat)["id"] for i,cat in enumerate((b,c,c,""))]
        query=lambda cat:members(q=prefix,category=cat)["total"]
        assert [query(x) for x in ["","none",a,b,c,d]]==[4,1,3,3,2,0],kind
        info=detail(b)
        assert info["directCount"]==1 and info["resourceCount"]==3 and info["descendantCount"]==1,info
        assert [x['id'] for x in info['trail']]==[a,b]
        update=dict(name="售后",parentId=d,revision=info["revision"],impactKey=info["impactKey"])
        api("PUT",base+"/categories/"+b,update)
        assert detail(c)["path"]=="平台 / 售后 / 换货" and query(a)==0 and query(d)==3
        assert members(q=rows[1])["items"][0]["revision"]==1
        # 目标分类失效、跨树引用时，业务对象不能被半创建。Agent 同时核对主图数量。
        root=api("GET","/catalog/workflows/items")["total"]
        for missing in [uid()]+([other] if other else []):
            create(prefix+"不可见",missing,409)
            assert members(q=prefix+"不可见")["total"]==0
            assert api("GET","/catalog/workflows/items")["total"]==root
        other=a
        # 旧预览之后新增归属应要求重新查看；旧批次冲突要整批回滚。
        previous=detail(c)
        reassigned=dict(items=[dict(id=rows[3],expected="")],categoryId=c)
        api("POST",base+"/assign",reassigned)
        api("POST",base+"/assign",reassigned)
        assert query(c)==3
        api("PUT",base+"/categories/"+c,dict(name="新址",parentId=a,revision=1,impactKey=previous['impactKey']),409)
        assert detail(c)["path"]=="平台 / 售后 / 换货"
        api("POST",base+"/assign",dict(items=[dict(id=rows[0],expected=b),dict(id=rows[3],expected="")],categoryId=d),409)
        assert detail(b)["directCount"]==1
        api("DELETE",base+"/categories/"+c,{"revision":1},409)
        api("DELETE",base+"/categories/"+a,{"revision":1})
        api("POST",base+"/assign",dict(items=[dict(id=rows[0],expected=b)],categoryId=a),409)
        assert query(b)==4
        other=b

    # 10,001 个分类。宽分支的目标在第 21 个 50 条分页，查找时不需要下载前 20 页。
    wide=group("宽分支")
    keys=[uid() for _ in range(1001)]
    if populate_wide:
        populate_wide(lab.rt,wide,keys)
    else:
        with closing(sqlite3.connect(lab.rt.dir/"workflows.sqlite3")) as db:
            db.executemany("INSERT INTO catalog_categories(id,kind,parent_id,name) VALUES(?,'functions',?,?)",
                           [(key,wide,f"层-{n:04d}") for n,key in enumerate(keys)])
            n=db.execute("SELECT count(*) FROM catalog_categories WHERE kind='functions'").fetchone()[0]
            db.executemany("INSERT INTO catalog_categories(id,kind,name) VALUES(?,'functions',?)",
                           [(uid(),f"分类{i:05d}") for i in range(n,10001)])
            db.commit()
    actual=api("GET",base+"/categories?"+urlencode(dict(q="层-1000")))
    assert len(actual["items"])==1 and actual["items"][0]["id"]==keys[-1]
    info=detail(keys[-1])
    assert info["trail"][-1]["page"]==21 and info["trail"][-2]["id"]==wide,info
    assert detail(wide)["descendantCount"]==1001
    seen=[]
    for page in range(1,22):
        part=api("GET",base+"/categories?"+urlencode(dict(parentId=wide,page=page)))
        assert part["more"]==(page<21)
        seen.extend(x["id"] for x in part["items"])
    assert seen==keys
    print("四类新建归类、跨树/失效目标整笔回滚、移动影响与并发变化、万节点树定位和 1,001 个同级项逐 ID 通过。")


def main():
    with Lab(seed=False) as lab:
        cases(lab)


if __name__=="__main__":
    main()

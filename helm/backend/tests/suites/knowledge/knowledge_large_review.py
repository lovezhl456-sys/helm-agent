"""009 QC-10，共享的 12,037 条知识在管理调整后批量更正、回归失败、修正重试。"""
from urllib.parse import quote
from tests.support.catalog.sheets import sheet
from tests.support.catalog.vectors import seed
from tests.support.quality.knowledge import asset, impact, prepare, published
from tests.support.quality.quality_support import Lab
from tests.support.quality.repairs import create


def run():
    with Lab(seed=False) as lab:
        def api(method,path,body=None):
            return asset(lab,method,path,body)
        lib=api("POST","/knowledge-bases",dict(name="换货政策"))["id"]
        kb="/knowledge-bases/"+lib
        seed(lab.rt,lib,stop=12035)
        old=[("C","门店换货","任意门店"),("A","尺码问题","原答复")]
        api("POST",kb+"/import",sheet(1,old,tags=["换货"]))
        def view():
            out=api("GET",kb+"/chunks?source="+quote("换货政策.csv")+"&sort=source")
            assert out["total"]==2 and out["chunkCount"]==12037
            return out["revision"],out["chunks"]
        first=view()
        prepare(lab,dict(libraries=[lib],contentTags=["换货"]))
        initial=api("GET","/agents/"+lab.agent)
        def hits():
            return api("POST",kb+"/search",dict(query="门店换货",contentTags=["换货"]))["hits"]
        candidates=hits()
        category=api("POST","/catalog/knowledge/categories",dict(name="门店"))["id"]
        scene=api("POST","/catalog/knowledge/scenes",dict(name="售后"))["id"]
        api("POST","/catalog/knowledge/assign",dict(items=[dict(id=lib,expected="")],categoryId=category))
        api("PUT","/catalog/knowledge/items/"+lib+"/scenes",dict(scenes=[scene],expected=[]))
        assert first==view() and hits()==candidates and initial==api("GET","/agents/"+lab.agent)
        def submit(answer):
            rows=[("A","尺码问题",answer),("C","门店换货","限直营门店")]
            data=sheet(first[0],rows,replace=True)
            preview=api("POST",kb+"/import-preview",data)
            assert preview["updated"]==2 and preview["removed"]==preview["added"]==0
            staged=api("POST",kb+"/import-review",data)
            return impact(lab,create(lab,staged["change"]))
        def score(req):
            return {"scores":[{"itemId":"refund","status":"fail" if "错误答复" in req["messages"][-1]["content"] else "pass","reason":"检查门店答复"}]}
        lab.model.answers["回归评测"]=score
        lab.model.answers["根据退款实际状态"]=lambda req:"错误答复" if "错误答复" in req["messages"][-1]["content"] else "允许"
        _,path,bad=submit("错误答复")
        assert not bad["canPublish"]
        published(lab,path,bad,409)
        assert first==view() and hits()==candidates
        _,path,ok=submit("门店客服")
        assert ok["canPublish"] and len(ok["changedRows"])==2
        released=published(lab,path,ok)
        now,rows=view()
        assert now==first[0]+1 and len(released["changedItems"])==2
        assert rows[0]["id"]==first[1][1]["id"] and rows[1]["id"]==first[1][0]["id"]
        assert [r["text"] for r in rows]==["答案：门店客服","答案：限直营门店"]
        assert all(r["tags"]==["换货"] for r in rows)
        print("12,037 共享知识内容，分类、场景、绑定和检索不变，2 行重排失败全批阻断、更正后统一发布。")


if __name__=="__main__":
    run()

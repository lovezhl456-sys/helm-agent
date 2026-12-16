"""011 AC-014 / 010 AC-034 / 009 QC-09、10，真实临时 Java 工作区，每个版本独立双侧回归。"""
import base64
import json
from urllib.parse import urlencode

from quality_review_knowledge import asset, impact, prepare, published
from quality_support import Lab, uid
from quality_us4 import create, until


def sheet(revision, rows, **fields):
    text="编号,问题,答案\n"+"".join(",".join(row)+"\n" for row in rows)
    return dict(revision=revision,filename="换货政策.csv",data=base64.b64encode(text.encode()).decode(),
                mapping={"identityColumn":"编号","search":["问题"],"display":["答案"],"metadata":["编号"]},**fields)


def run():
    with Lab(seed=False) as lab:
        def api(path,method="GET",body=None,code=200,key=None):
            status,obj=lab.rt.api(method,path,body,key or uid())
            assert status==code,(method,path,status,str(obj)[:350])
            return obj
        lib=api("/knowledge-bases","POST",dict(name="换货政策"),201)["id"]
        kb="/knowledge-bases/"+lib
        def get_rows():
            return api(kb+"/chunks?"+urlencode({"source":"换货政策.csv","sort":"source"}))["chunks"]
        first=sheet(1,[("A","尺码问题","第一次答复"),("B","联系商家","商家入口")],tags=["换货"])
        api(kb+"/import","POST",first)
        a,b=get_rows()
        prior=api(kb+"/chunks/"+a["id"])
        api(kb+"/chunks/"+a["id"],"PUT",dict(prior,active=False))
        before=api(kb)
        prepare(lab,dict(libraries=[lib],contentTags=["换货"]))
        base=lab.agent
        first_version=lab.release
        prepare(lab,dict(libraries=[lib],contentTags=["换货"]))
        second=lab.agent
        api(kb+"/faqs","POST",dict(question="任意",answer="绕过",revision=before["revision"]),409)
        assert api(kb)["revision"]==before["revision"]
        rows=[("C","门店换货","任意门店"),("A","尺码问题","新尺码答复")]
        data=sheet(before["revision"],rows,replace=True)
        form=api(kb+"/import-preview","POST",data)
        assert [form[k] for k in ("added","updated","removed","reactivated","protectedReleases")]==[1,1,1,1,2]
        assert api(kb+"/import-review","POST",data,409)["error"]["code"]=="REACTIVATION_REQUIRED"
        assert api(kb+"/import","POST",dict(data,confirmReactivation=True),409)["error"]["code"]=="KNOWLEDGE_REVIEW_REQUIRED"
        for entries in [[("A","重复","一"),("A","重复","二")],[("","空白","三")]]:
            api(kb+"/import-review","POST",sheet(before["revision"],entries,replace=True),400)
        assert api(kb)==before
        def submit(rows):
            request=sheet(before["revision"],rows,replace=True,confirmReactivation=True)
            token=uid()
            staged=api(kb+"/import-review","POST",request,key=token)
            assert staged==api(kb+"/import-review","POST",request,key=token)
            assert api(kb+"/import-review","POST",dict(request,tags=["其他"]),409,token)["error"]["code"]=="IDEMPOTENCY_CONFLICT"
            assert staged["change"]["after"]["tableImportId"]==token
            assert "data" not in staged and "body" not in staged and "content" not in staged
            assert api(kb)==before
            return impact(lab,create(lab,staged["change"]))
        def score(req):
            obj=json.loads(req["messages"][-1]["content"])
            failed="不得上线" in json.dumps(obj["outputs"],ensure_ascii=False)
            return {"scores":[{"itemId":"refund","status":"fail" if failed else "pass","reason":"核对新内容"}]}
        lab.model.answers["回归评测"]=score
        def answer(req):
            return "不得上线" if "错误内容" in req["messages"][-1]["content"] else "允许"
        lab.model.answers["根据退款实际状态"]=answer
        _,path,bad=submit([("C","门店换货","任意门店"),("A","尺码问题","错误内容")])
        assert not bad["canPublish"],bad["results"]
        published(lab,path,bad,409)
        assert api(kb)==before
        job,path,ok=submit(rows)
        assert ok["canPublish"] and ok["referenceCount"]==2
        assert len(ok["changedRows"])==3 and any(c["action"]=="delete" for c in ok["changedRows"])
        assert set(r["agentId"] for r in ok["references"])=={base,second}
        for report in ok["results"]:
            assert report["previewCovered"] and not report["missingCases"] and not report["missingPaths"]
            assert report["pathCoverage"][0]["covered"]
            assert any(any(h["text"]=="答案：新尺码答复" and h["id"]==a["id"] for h in p["hits"])
                      for p in report["previews"] if p["side"]=="candidate")
            batch=lab.call("GET","/replays/"+report["batchId"])
            assert batch["releaseId"]==batch["baselineReleaseId"]==report["releaseId"]
            assert all("sampleRef" in x for x in batch["cases"])
        # 仅用一次检索或复用另一变更的合成问题不能代替整批覆盖。
        route="/agents/"+second+"/replays"
        body=dict(candidateId=job["candidateId"],impactId=ok["impactId"],baselineReleaseId=lab.release)
        refs=[c["sampleRef"] for c in ok["affectedCases"] if c["agentId"]==second]
        assert len(refs)==3
        lab.call("POST",route,dict(body,cases=[dict(sampleRef=refs[0]+"invalid")]),code=404)
        part=lab.call("POST",route,dict(body,cases=[dict(sampleRef=refs[0])]))
        until(lab,"/replays/"+part["batchId"],{"completed"})
        incomplete=lab.call("GET",path+"/impact")
        assert not incomplete["canPublish"]
        skipped=next(r for r in incomplete["results"] if r["agentId"]==second)
        assert {c["sampleRef"] for c in skipped["missingCases"]}==set(refs[1:])
        published(lab,path,incomplete,409)
        published(lab,path,ok,409)
        complete=lab.call("POST",route,dict(body,cases=[dict(sampleRef=x) for x in refs]))
        until(lab,"/replays/"+complete["batchId"],{"completed"})
        ok=lab.call("GET",path+"/impact")
        assert ok["canPublish"]
        published(lab,path,dict(ok,batchIds=ok["batchIds"][1:]),409)
        # 场景与归类影响选库，不应使报告失效。
        scene=api("/catalog/knowledge/scenes","POST",dict(name="培训"),201)
        api("/catalog/knowledge/items/"+lib+"/scenes","PUT",dict(scenes=[scene["id"]],expected=[]))
        category=api("/catalog/knowledge/categories","POST",dict(name="售后"),201)
        api("/catalog/knowledge/assign","POST",dict(items=[dict(id=lib,expected="")],categoryId=category["id"]))
        assert api(kb)==before
        assert lab.call("GET",path+"/impact")["canPublish"]
        assert lab.call("GET",f"/agents/{base}/releases")["stableReleaseId"]==first_version
        actual=published(lab,path,ok)
        assert actual["status"]=="published" and len(actual["changedItems"])==3
        new,amended=get_rows()
        assert amended["id"]==a["id"] and amended["line"]==3 and amended["active"] and amended["tags"]==["换货"]
        assert api(kb+"/chunks/"+b["id"],code=404)["error"]["code"]=="CHUNK_NOT_FOUND"
        assert api(kb+"/chunks/"+new["id"])["original"]["编号"]=="C"
        assert api(kb)["revision"]==before["revision"]+1
        published(lab,path,ok,409)
        assert api(kb)["revision"]==before["revision"]+1
        # 使用已发出的审核号重新提案时，不可默默基于新内容再次构建。
        assert api(kb+"/import-review","POST",dict(data,confirmReactivation=True),409)["error"]["code"]=="REVISION_CONFLICT"
        print("表格行身份、恢复单独确认、两引用版本、缺证阻断、场景分类、原子发布和幂等检查通过。")


if __name__=="__main__":
    run()

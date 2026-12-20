"""011 AC-019 真实 BGE 混合检索。仅使用 Java 的临时数据库及本地已校验的编码器。"""
import hashlib
import http.client
import json
import time
from tests.support.runtime_support import ROOT, Runtime
from tests.support.catalog.vectors import (
    ENCODER,
    QUESTION,
    PARAPHRASE,
    UNRELATED,
    TARGET,
    identity,
    seed,
    exhaustive,
)


def verify(rt):
    status,lib=rt.api("POST","/knowledge-bases",{"name":"换货政策"})
    assert status==201
    k=lib["id"]
    prefix="/knowledge-bases/"+k
    seed(rt,k)
    from urllib.parse import urlencode
    def rows(**params):
        status,items=rt.api("GET",prefix+"/chunks?"+urlencode(params))
        assert status==200,(status,items)
        return items
    first=rows()
    assert first["total"]==12037 and rows(page=201)["chunks"][0]["id"]==identity(TARGET)
    found=rows(q=QUESTION)
    assert {x["id"] for x in found["chunks"]}=={identity(n) for n in (3,4,5,6,7,8,TARGET)}
    assert rows(q=QUESTION,active="false")["chunks"][0]["id"]==identity(7)
    assert rows(q=identity(TARGET))["chunks"][0]["title"]=="门店.csv · 第 4002 行"

    timings={}
    def call(stage,q=QUESTION,tags=("换货",)):
        conn=http.client.HTTPConnection("127.0.0.1",rt.port,timeout=600)
        start=time.monotonic()
        try:
            data=json.dumps(dict(query=q,topK=3,contentTags=tags),ensure_ascii=False)
            conn.request("POST","/api/model-ui/v1"+prefix+"/search",body=data.encode(),
                         headers={"Origin":rt.origin,"Content-Type":"application/json"})
            response=conn.getresponse()
            result=json.loads(response.read())
            assert response.status==200,(response.status,result)
        finally:
            conn.close()
        timings[stage]=round(time.monotonic()-start,3)
        hits=result["hits"]
        expected=exhaustive(rt,k,q,tags,3)
        assert [(h["id"],h["revision"],h["tags"]) for h in hits]==[v[1:] for v in expected], (stage,expected,[(h["id"],h["revision"],h["tags"]) for h in hits])
        assert all(abs(row[0]-h["score"])<.000006 for h,row in zip(hits,expected))
        assert not any(h["id"] in (identity(7),identity(8)) for h in hits)
        print(stage,timings[stage],[h["id"][-5:] for h in hits],flush=True)
        return hits
    def cached():
        return rt.sql("SELECT count(*) FROM kb_chunks WHERE library_id=? AND vector IS NOT NULL",(k,))[0][0]
    assert cached()==0
    cold=call("cold")
    assert cached()==12035 and len(cold)==3 and any(h["id"]==identity(TARGET) for h in cold)
    assert cold==call("warm")
    paraphrase=call("paraphrase",PARAPHRASE)
    assert len(paraphrase)==3 and any(h["semanticScore"]>0 for h in paraphrase)
    assert len(call("one",tags=("仅此条",)))==1
    assert not call("none",UNRELATED)
    path=prefix+"/chunks/"+identity(TARGET)
    status,info=rt.api("GET",path)
    assert status==200 and info["line"]==4002 and info["original"]["问题"]==QUESTION
    body=dict(searchText=QUESTION+"，更换请找卖家",text="请联系订单页商家",revision=info["revision"],active=True)
    assert rt.api("PUT",path,body)[0]==200 and cached()==12034
    after=call("changed")
    assert cached()==12035 and any(h["id"]==identity(TARGET) and h["revision"]==2 for h in after)
    rt.end()
    rt.extra_env["MODEL_UI_KNOWLEDGE_RUNTIME"]=str(rt.dir/"intentionally-missing")
    rt.start()
    status,err=rt.api("POST",prefix+"/search",dict(query=QUESTION,topK=3,contentTags=["换货"]))
    assert status==503 and err["error"]["code"]=="SEMANTIC_UNAVAILABLE"
    return {"rows":12037,"indexed":cached(),"eligibleForMainQuery":12035,"seconds":timings,
            "disabledEncoder":err["error"]["code"],"failureCount":0,
            "modelDigest":hashlib.sha256((ENCODER/"model/model.onnx").read_bytes()).hexdigest()}


if __name__=="__main__":
    rt=Runtime(ROOT/"deploy/java-test-service.sh")
    rt.extra_env["MODEL_UI_KNOWLEDGE_RUNTIME"]=str(ENCODER)
    try:
        rt.start()
        print(json.dumps(verify(rt),ensure_ascii=False))
    except Exception:
        print(rt.log.read_text()[-650:])
        raise
    finally:
        rt.close()

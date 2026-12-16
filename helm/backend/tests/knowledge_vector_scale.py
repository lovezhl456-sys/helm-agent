"""011 AC-019 真实 BGE 混合检索。仅使用 Java 的临时数据库及本地已校验的编码器。"""
import array
import base64
from collections import Counter
from contextlib import closing
import hashlib
import http.client
import json
import math
from pathlib import Path
import re
import sqlite3
import subprocess
import time
import unicodedata

from runtime_support import ROOT, Runtime

ENCODER = ROOT / "target/knowledge-runtime"
QUESTION = "换货找谁办理"
PARAPHRASE = "尺码不合适想调大一号，联系哪儿"
UNRELATED = "银河系中心黑洞质量"
TARGET = 10001


def identity(i):
    return f"10000000-0000-4000-8000-{i:012d}"


def corpus(n):
    samples = {3: "换货找谁办理，门店客服", 4: "换货找谁办理，快递客服",
               5: "换货找谁办理，网店客服", 6: "换货找谁办理，个人渠道",
               7: "换货找谁办理，已停用", 8: "换货找谁办理，其他标签",
               TARGET: QUESTION, 12036: "衣服尺码不合适，换大号请在订单中找卖家",
               12035: "尺寸不合适换大一号可以咨询商家",
               12034: "尺码太小联系卖家调整为大一号"}
    return samples.get(n, f"PN{n:05d} 配件仓架")


def seed(rt, library, start=1, stop=12037):
    def rows():
        for n in range(start, stop+1):
            is_faq=n<=6000
            value=corpus(n)
            tags=["换货"] if n!=8 else ["退款"]
            if n==4:tags.append("仅此条")
            row=dict(title=value if is_faq else f"门店.csv · 第 {n-5999} 行",
                     text="柜台答复 "+str(n), searchText=value, tags=tags, metadata={})
            if is_faq:
                row.update(question=value,answer=row["text"],alternatives=[])
            else:
                row.update(original={"编号":str(n),"问题":value,"答复":row["text"]},
                           mapping={"identityColumn":"编号","search":["问题"],"display":["答复"],"metadata":[]})
            yield (identity(n),library,"faq" if is_faq else "table",
                   "FAQ" if is_faq else "门店.csv","",0 if is_faq else n-5999,
                   json.dumps(row,ensure_ascii=False),1,int(n!=7))
    with closing(sqlite3.connect(rt.dir/"workflows.sqlite3")) as db:
        db.executemany("""INSERT INTO kb_chunks(id,library_id,kind,source,sheet,line,content,revision,active)
                      VALUES(?,?,?,?,?,?,?,?,?)""", rows())
        db.commit()


def vector(text):
    values=array.array("f")
    values.frombytes(base64.b64decode(text))
    assert len(values)==512
    return values


def encode_query(query):
    text=json.dumps(["为这个句子生成表示以用于检索相关文章："+query]).encode()
    return vector(json.loads(subprocess.check_output([str(ENCODER/"python/bin/python"),"-I",str(ENCODER/"encode.py")],
                  input=text,timeout=60))[0])


def terms(text):
    value=unicodedata.normalize("NFKC",text).lower().strip()
    out=set()
    for part in re.findall(r"[\u4e00-\u9fff]+|[a-z0-9]+",value):
        if len(part)>1 and "\u4e00"<=part[0]<="\u9fff":
            out.update(part[i:i+2] for i in range(len(part)-1))
        else:out.add(part)
    return out


def exhaustive(rt,library,query,wanted,limit):
    # 独立遍历所有可用行和持久化文档向量，用全排序和独立编码的查询作对照。
    q=encode_query(query)
    words=terms(query)
    docs=[]
    frequencies=Counter()
    with closing(sqlite3.connect(rt.dir/"workflows.sqlite3")) as db:
        for key,rev,content,stored in db.execute("SELECT id,revision,content,vector FROM kb_chunks WHERE library_id=? AND active=1",(library,)):
            row=json.loads(content)
            if wanted and not set(wanted).intersection(row["tags"]):continue
            idx=row["searchText"]
            matched=words & terms(idx)
            frequencies.update(matched)
            cos=sum(a*b for a,b in zip(q,vector(stored)))
            docs.append((key,rev,row["tags"],matched,idx,cos))
    weights={w:math.log1p((len(docs)+.5)/(frequencies[w]+.5)) for w in words}
    total=sum(weights.values())
    results=[]
    for key,rev,tags,matched,idx,cos in docs:
        lex=sum(weights[w] for w in matched)/total if total else 0
        if words and query in idx:lex=1
        if lex<.14:lex=0
        sem=(min(1,cos)-.32)/.68 if cos>=.48 else 0
        score=.45*lex+.55*sem
        if score>0:results.append((score,key,rev,tags))
    return sorted(results,key=lambda x:(-x[0],x[1]))[:limit]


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

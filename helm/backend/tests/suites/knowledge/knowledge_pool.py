"""使用本机真实 BGE 与同一批 12,037 个切片，按相同并发对照冷索引与热查询。"""
import argparse
import concurrent.futures
import http.client
import json
import math
import shutil
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from tests.support.catalog.vectors import ENCODER, QUESTION, PARAPHRASE, seed, identity
from tests.support.runtime_support import Runtime, ROOT


def search(rt, library, question, tags, barrier=None):
    conn=http.client.HTTPConnection("127.0.0.1",rt.port,timeout=300)
    try:
        if barrier:
            barrier.wait(timeout=30)
        start=time.perf_counter()
        data=json.dumps(dict(query=question,topK=3,contentTags=tags)).encode()
        conn.request("POST","/api/model-ui/v1/knowledge-bases/"+library+"/search",body=data,
                     headers={"Origin":rt.origin,"Content-Type":"application/json"})
        response=conn.getresponse()
        body=json.loads(response.read())
        duration=(time.perf_counter()-start)*1000
        if response.status==429:
            assert body["error"]["code"]=="SEMANTIC_BUSY",body
            return response.status,duration,None
        if response.status>=500:
            return response.status,duration,None
        assert response.status==200,(response.status,body)
        return response.status,duration,[(x["id"],x["score"]) for x in body["hits"]]
    finally:
        conn.close()


def group(rt,library,clients,rounds,question=QUESTION):
    results=[]
    with concurrent.futures.ThreadPoolExecutor(clients) as pool:
        for _ in range(rounds):
            gate=threading.Barrier(clients)
            futures=[pool.submit(search,rt,library,question,["换货"],gate) for _ in range(clients)]
            results.extend(f.result() for f in futures)
    timings=sorted(ms for status,ms,_ in results if status==200)
    if not timings:
        return dict(count=len(results),ok=0,busy=sum(s==429 for s,*_ in results),
                    errors=sum(s>=500 for s,*_ in results),p50=None,p95=None,rank=None)
    values=[hits for status,_,hits in results if status==200]
    assert all(v==values[0] for v in values) and len(values[0])==3
    return dict(count=len(results),ok=len(values),busy=sum(s==429 for s,*_ in results),
                errors=sum(s>=500 for s,*_ in results),
                p50=round(timings[math.ceil(.50*len(timings))-1],1),
                p95=round(timings[math.ceil(.95*len(timings))-1],1),rank=values[0])


def run(reference=None):
    rt=Runtime(ROOT/"deploy/java-test-service.sh")
    try:
        enc=rt.dir/"encoder"
        enc.mkdir()
        for resource in ("python","model"):
            (enc/resource).symlink_to((ENCODER/resource).resolve())
        shutil.copyfile(ROOT/"src/knowledge/encode.py",enc/"encode.py")
        rt.extra_env["MODEL_UI_KNOWLEDGE_RUNTIME"]=str(enc)
        if reference:
            shutil.copyfile(reference,rt.dir/"acceptance-service.jar")
        rt.start()
        status,library=rt.api("POST","/knowledge-bases",{"name":"隔离并发检索"})
        assert status==201
        key=library["id"]
        seed(rt,key)
        data={}
        for clients in (1,5,10):
            rt.end()
            with closing(sqlite3.connect(rt.dir/"workflows.sqlite3")) as conn:
                conn.execute("UPDATE kb_chunks SET vector=NULL,vector_model=NULL WHERE library_id=?",(key,))
                conn.commit()
            rt.start()
            cold=group(rt,key,clients,1)
            warm=group(rt,key,clients,4)
            if cold["rank"] and warm["rank"]:assert cold["rank"]==warm["rank"]
            for sample in (cold,warm):
                if sample["rank"]:assert [v[0] for v in sample["rank"]]==[identity(x) for x in (10001,6,3)]
            data[clients]=dict(cold=cold,warm=warm)
            print("reference" if reference else "current",clients,json.dumps(data[clients]),flush=True)
            if not reference:
                assert cold["busy"]==warm["busy"]==cold["errors"]==warm["errors"]==0
                state=rt.api("GET","/operations")[1]["retrieval"]
                assert state["persistent"] and state["indexLoads"]==1 and state["starts"]<=2,state
        check=search(rt,key,PARAPHRASE,["换货"])
        assert [v[0] for v in check[2]]==[identity(x) for x in (12034,12035,12036)]
        assert [v[0] for v in search(rt,key,QUESTION,["仅此条"])[2]]==[identity(4)]
        assert search(rt,key,QUESTION,["无合格内容"])[2]==[]
        if not reference:
            status,new=rt.api("POST","/knowledge-bases",{"name":"相同问题的另一个库"})
            assert status==201
            path="/knowledge-bases/"+new["id"]
            assert rt.api("POST",path+"/faqs",dict(question=QUESTION,answer="仅第二库",revision=new["revision"]))[0] in (200,201)
            before=rt.api("GET","/operations")[1]["retrieval"]["queryHits"]
            other=search(rt,new["id"],QUESTION,[])[2]
            after=rt.api("GET","/operations")[1]["retrieval"]
            assert len(other)==1 and after["queryHits"]==before+1 and not other[0][0].startswith("10000000-"),(other,after)
            print("两个库共用查询向量，标签与候选隔离",json.dumps(after),flush=True)
        return data
    finally:
        exhausted=rt.log.exists() and "OutOfMemoryError" in rt.log.read_text()
        rt.close()
        if exhausted:
            print("基线" if reference else "当前版本","JVM 出现 OutOfMemoryError",flush=True)
            assert reference


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--reference-jar",type=Path,help="可选，仅允许传入本机已审查的旧版测试 JAR")
    args=parser.parse_args()
    baseline=run(args.reference_jar) if args.reference_jar else None
    now=run()
    if baseline:
        for clients in now:
            for mode in ("cold","warm"):
                expected=baseline[clients][mode]["rank"]
                if expected:assert now[clients][mode]["rank"]==expected

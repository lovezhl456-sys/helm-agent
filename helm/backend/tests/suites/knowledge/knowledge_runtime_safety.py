"""常驻编码器进程中断、向量回填与修订并发，以及共享发布前预计算。只使用本地测试数据。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import json
import re
import sys
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.faq import faq
from tests.support.quality.knowledge import asset, prepare, impact
from tests.support.quality.repairs import create
from tests.support.runtime_support import await_value


def vectors(lab, lib):
    assert re.fullmatch("[0-9a-f-]{36}",lib)
    sql="SELECT COUNT(*) FROM kb_chunks WHERE vector IS NOT NULL AND vector_model IS NOT NULL AND library_id='"+lib+"'"
    if getattr(lab.rt,"mydb",None):
        from tests.support.mysql_support import dbsql
        return int(dbsql(sql,lab.rt.mydb))
    return lab.rt.sql(sql)[0][0]


def persistent(lab):
    base=lab.rt.dir/"frames"
    (base/"python"/"bin").mkdir(parents=True)
    (base/"python"/"bin"/"python").symlink_to(sys.executable)
    (base/"model").mkdir()
    for f in ("model.onnx","tokenizer.json"):
        (base/"model"/f).touch()
    (base/"encode.py").write_text('''import base64,struct,json,sys,time
from pathlib import Path
HELM_ENCODER_PROTOCOL = 1
assert sys.argv[1:]==["--serve"]
here=Path(__file__).parent
for line in sys.stdin:
    batch=json.loads(line)
    if (here/"broken").exists():
        print("[",end="",flush=True)
        sys.exit(1)
    if (here/"wait").exists():
        (here/"ready").touch()
        for n in range(150):
            if not (here/"wait").exists():break
            time.sleep(.04)
    vec=base64.b64encode(struct.pack("<512f",1,*([0]*511))).decode()
    print(json.dumps([vec for _ in batch]),flush=True)
''')
    lab.rt.extra_env["MODEL_UI_KNOWLEDGE_RUNTIME"]=str(base)
    return base


def frames():
    lab=Lab(seed=False)
    enc=persistent(lab)
    with lab,ThreadPoolExecutor(2) as pool:
        lib=asset(lab,"POST","/knowledge-bases",dict(name="并发修订"))["id"]
        path="/knowledge-bases/"+lib
        chunk=asset(lab,"POST",path+"/faqs",dict(question="门店换货",answer="原答复",tags=["换货"],revision=1))
        target=path+"/chunks/"+chunk["id"]
        query=dict(query="门店换货",contentTags=["换货"])
        (enc/"broken").touch()
        err=asset(lab,"POST",path+"/search",query,expected=(503,))
        assert err["error"]["code"]=="SEMANTIC_UNAVAILABLE" and vectors(lab,lib)==0
        (enc/"broken").unlink()
        (enc/"wait").touch()
        call=pool.submit(asset,lab,"POST",path+"/search",query)
        try:
            await_value(lambda:(enc/"ready").exists(),bool)
            asset(lab,"PUT",target,dict(question="退款时限",answer="更新后答复",tags=["退款"],revision=1,active=True))
        finally:
            (enc/"wait").unlink()
        first=call.result()
        assert first["revision"]==2 and first["hits"][0]["text"]=="原答复"
        assert vectors(lab,lib)==0  # 已修订行不能接收旧批次的向量
        assert asset(lab,"POST",path+"/search",query)["hits"]==[]
        query=dict(query="退款时限",contentTags=["退款"])
        second=asset(lab,"POST",path+"/search",query)
        assert second["revision"]==3 and second["hits"][0]["text"]=="更新后答复"
        assert vectors(lab,lib)==1
        third=asset(lab,"POST",path+"/search",query)
        assert third==second
        state=asset(lab,"GET","/operations")["retrieval"]
        assert state["failures"]==1 and state["starts"]==2 and state["queryHits"]>=1,state
        assert not any(t in json.dumps(state,ensure_ascii=False) for t in ("门店换货","退款时限","原答复"))
        print("半帧丢弃、下一次重建、并发改写、旧标签无命中和状态脱敏通过",flush=True)


def publish():
    lab=Lab(seed=False)
    enc=persistent(lab)
    with lab:
        lib=asset(lab,"POST","/knowledge-bases",dict(name="共享知识写入"))["id"]
        prepare(lab,dict(libraries=[lib]))
        _,path,report=impact(lab,create(lab,faq(lib)))
        assert report["canPublish"] and vectors(lab,lib)==0
        body={k:report[k] for k in ("batchIds","impactId","impactDigest")}
        body.update(expectedRevision=report["revision"],reason="隔离环境发布验收")
        key=uid()
        # 重启清空临时向量。发布前重算失败必须保留原知识版本和有效审批。
        lab.rt.end()
        (enc/"broken").touch()
        lab.rt.start()
        failed=lab.call("POST",path+"/publish",body,503,key=key)
        assert failed["error"]["code"]=="SEMANTIC_UNAVAILABLE"
        assert vectors(lab,lib)==0 and asset(lab,"GET","/knowledge-bases/"+lib)["revision"]==1
        (enc/"broken").unlink()
        receipt=lab.call("POST",path+"/publish",body,200,key=key)
        assert vectors(lab,lib)==1 and receipt["toRevision"]==2
        assert lab.call("POST",path+"/publish",body,200,key=key)==receipt
        print("隔离预览、编码失败无写入、同键重试发布前预计算、幂等回执通过",flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--mysql",action="store_true")
    args=parser.parse_args()
    ctx=nullcontext()
    if args.mysql:
        from tests.support.mysql_support import temporary_mysql
        ctx=temporary_mysql()
    with ctx:
        frames()
        publish()

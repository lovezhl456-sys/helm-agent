"""011 单库万条管理、检索和覆写确认，使用临时 SQLite、测试向量服务。"""
import base64
import json
import math
import sqlite3
from contextlib import closing
from urllib.parse import urlencode

from agent_preprocessors import check_api
from quality_support import Lab, uid


def seed(lab, library):
    # 固定长度 ID 使预期页码与稳定排序完全可比。
    def rows():
        for n in range(1,12038):
            faq = n <= 6000
            identity = f"10000000-0000-4000-8000-{n:012d}"
            alias = "别名金丝雀" if n == 1 else "验收"
            text = "款" if n == 2 else "办理说明"+str(n)
            title = "退" if n == 2 else ("问题" if faq else "表行")+str(n)
            query = "独有词%_退款" if n == 10001 else title
            record={"title":title,"searchText":query,"text":text,
                    "tags":["末页"] if n > 12030 else ["售后"],"metadata":{}}
            if faq:
                record.update(question=title,alternatives=[alias],answer=text)
            yield (identity,library,"faq" if faq else "table","FAQ" if faq else "出行.csv","",n,
                   json.dumps(record,ensure_ascii=False),1,int(n!=12036))
    with closing(sqlite3.connect(lab.rt.dir/'workflows.sqlite3')) as conn:
        conn.executemany("INSERT INTO kb_chunks(id,library_id,kind,source,sheet,line,content,revision,active) VALUES(?,?,?,?,?,?,?,?,?)",rows())
        conn.commit()


def run():
    with Lab(seed=False) as lab:
        api=lambda *a:check_api(lab,*a)
        lib=api("POST","/knowledge-bases",{"name":"规模验收"},201)
        base="/knowledge-bases/"+lib["id"]
        seed(lab,lib["id"])
        def query(**args):
            return api("GET",base+"/chunks?"+urlencode(args))
        first=query()
        assert (first["total"],first["pages"],first["pageSize"])==(12037,241,50)
        assert len(first["chunks"])==50 and "original" not in first["chunks"][0]
        assert query(q="别名金丝雀")["total"]==1
        assert query(q="退款")["total"]==1
        assert query(q="%_")["total"]==1
        disabled=query(kind="table",source="出行",tags="末页",active="false")
        assert disabled["total"]==1 and not disabled["chunks"][0]["active"]
        for size in (20,50,100):
            last=query(pageSize=size,page=math.ceil(12037/size),sort="id")
            assert len(last["chunks"])==12037%size
        for invalid in ("0","-1","1.5","242"):
            api("GET",base+"/chunks?page="+invalid,None,400)
        snapshot=first["snapshot"]
        seen=[]
        for n in range(1,242):
            page=query(page=n,snapshot=snapshot)
            seen.extend(int(x["id"][-12:]) for x in page["chunks"])
        assert seen==list(range(1,12038))
        target=query(page=201)["chunks"][0]
        assert target["id"].endswith("10001")
        assert query(q=target["id"])["total"]==1
        assert api("GET",base+"/chunks/"+target["id"])["line"]==10001
        faq={"question":"新增问法","answer":"回执","revision":first["revision"]}
        request=uid()
        result=api("POST",base+"/faqs",faq,201,request)
        assert result["library"]["chunkCount"]==12038
        assert api("POST",base+"/faqs",faq,201,request)==result
        api("POST",base+"/faqs",dict(faq,question="另一个问题"),409,request)
        assert query(snapshot=snapshot)["total"]==12037 and query()["total"]==12038
        body={"filename":"确认表格.csv","mapping":{"search":["编号"],"display":["内容"],"metadata":[],"identityColumn":"编号"},
              "revision":result["library"]["revision"],"data":base64.b64encode("编号,内容\nA,甲\nB,乙".encode()).decode()}
        request=uid()
        imported=api("POST",base+"/import",body,200,request)
        assert api("POST",base+"/import",body,200,request)==imported
        api("POST",base+"/import",dict(body,filename="修改.csv"),409,request)
        p=query(source="确认表格")
        original=next(c for c in p["chunks"] if c["line"]==2)
        path=base+"/chunks/"+original["id"]
        before=api("GET",path)
        api("PUT",path,dict(before,active=False,tags=["原标签"]))
        saved=query(source="确认表格")
        body.update(revision=saved["revision"],replace=True,data=base64.b64encode("编号,内容\nC,丙\nA,甲新".encode()).decode())
        preview=api("POST",base+"/import-preview",body)
        assert [preview[k] for k in ("added","updated","removed","reactivated")]==[1,1,1,1]
        api("POST",base+"/import",body,409)
        assert not api("GET",path)["active"] and query()["revision"]==body["revision"]
        api("POST",base+"/import",dict(body,confirmReactivation=True))
        amended=api("GET",path)
        assert amended["active"] and amended["line"]==3 and amended["tags"]==["原标签"]
        api("GET",base+"/chunks?source="+urlencode({"s":"确认表格"})[2:]+"&snapshot="+saved["snapshot"],None,409)
        hits=api("POST",base+"/search",{"query":"独有词%_退款","topK":3})["hits"]
        assert len(hits)<=3 and any(x["id"]==target["id"] for x in hits)
        assert api("POST",base+"/search",{"query":"独有词%_退款","topK":3})["hits"]==hits
        print("12,037 条深页及遍历、字面搜索、停用与重导确认、重试、快照失效、冷/热检索通过。")


if __name__=="__main__":
    run()

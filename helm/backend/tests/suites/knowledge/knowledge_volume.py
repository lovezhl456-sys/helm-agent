"""011 AC-014 以真实 HTTP 累计导入，独立库核对边界、幂等及受保护整批发布。"""
import base64
import json
import time

from tests.support.catalog.sheets import sheet
from tests.support.catalog.vectors import seed
from tests.support.quality.knowledge import impact, prepare, published
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.repairs import create


def ordinary(lab):
    status,lib=lab.rt.api("POST","/knowledge-bases",dict(name="累积表格和 FAQ"))
    assert status==201
    kb="/knowledge-bases/"+lib["id"]
    seen=[]
    def post(kind,body,repeat=False):
        token=uid()
        path=kb+"/"+kind
        body=dict(body,revision=lib["revision"])
        code,result=lab.rt.api("POST",path,body,token)
        assert code in (200,201),(code,result)
        assert result["library"]["revision"]==lib["revision"]+1
        if repeat:
            assert (code,result)==lab.rt.api("POST",path,body,token)
            changed=dict(body,tags=["另一次"])
            assert lab.rt.api("POST",path,changed,token)[0]==409
        lib.update(result["library"])
        return result
    def table(i,count):
        values=[(str(j+1),"关键词"+str(i*500+j+1),"办理说明") for j in range(count)]
        data=sheet(lib["revision"],values)
        data["filename"]=str(i+1)+".csv"
        preview=lab.rt.api("POST","/knowledge-bases/preview",data)[1]
        assert (preview["rowCount"],len(preview["preview"]))==(count,5)
        return post("import",data,i==0)
    def check(total):
        assert lib["chunkCount"]==total
        first=lab.rt.api("GET",kb+"/chunks?sort=id")[1]
        assert first["total"]==total and first["revision"]==lib["revision"]
        seen.append(total)
    for i in range(12):
        result=table(i,500)
        assert result["imported"]==500 and result["library"]["chunkCount"]==500*(i+1)
    check(6000)
    faq_ids=set()
    for i in range(6000):
        body=dict(question="相同问题" if i<2 else "问法"+str(i),answer="答复")
        result=post("faqs",body,i==0)
        assert result["id"] not in faq_ids
        faq_ids.add(result["id"])
        if i+1 in (3999,4000,4001,6000):check(i+6001)
    assert table(12,37)["imported"]==37
    check(12037)
    assert lab.rt.api("GET",kb+"/chunks?kind=faq")[1]["total"]==6000
    assert lab.rt.api("GET",kb+"/chunks?kind=table")[1]["total"]==6037
    assert len(lab.rt.api("GET",kb+"/chunks?page=241")[1]["chunks"])==37
    return seen


def limits(lab):
    code,lib=lab.rt.api("POST","/knowledge-bases",dict(name="单批限额"))
    assert code==201
    kb="/knowledge-bases/"+lib["id"]
    def sample(rows,cols,size=None):
        head=",".join(f"x{i}" for i in range(cols))+"\n"
        row=",".join(["x"]*cols)+"\n"
        text=head+row*rows
        if size is not None:
            # 保持行数、列数和映射不变，只在未参与检索、展示的末列填充。
            width,extra=divmod(size-len(text),rows)
            text=head+"".join(row[:-1]+"z"*(width+int(i<extra))+"\n" for i in range(rows))
            assert len(text.encode())==size
        return dict(filename=f"单批{rows}-{cols}-{size}.csv",data=base64.b64encode(text.encode()).decode(),
                    mapping=dict(search=["x0"],display=["x1"],metadata=[]),revision=lib["revision"])
    for rows,cols,size,valid in ((500,2,None,True),(501,2,None,False),(1,80,None,True),(1,81,None,False),
                                 (200,3,700000,True),(200,3,700001,False)):
        data=sample(rows,cols,size)
        status,preview=lab.rt.api("POST","/knowledge-bases/preview",data)
        assert status==(200 if valid else 422),(status,preview)
        status,receipt=lab.rt.api("POST",kb+"/import",data,uid())
        assert status==(200 if valid else 422),(status,receipt)
        if valid:
            assert receipt["imported"]==rows and len(preview["preview"])==min(rows,5)
            lib=receipt["library"]
        current=lab.rt.api("GET",kb+"/chunks")[1]
        assert current["total"]==lib["chunkCount"] and current["revision"]==lib["revision"]
    return 6


def protected(lab,count):
    status,lib=lab.rt.api("POST","/knowledge-bases",dict(name="待统一发布的共享库"))
    assert status==201
    kb="/knowledge-bases/"+lib["id"]
    seed(lab.rt,lib["id"],stop=count)
    prepare(lab,dict(libraries=[lib["id"]],contentTags=["换货"]))
    req=sheet(1,[("新增A","进度查询入口","订单详情"),("新增B","换货申请方式","联系客服")],tags=["换货"])
    assert lab.rt.api("POST",kb+"/import",req,uid())[0]==409
    status,data=lab.rt.api("POST",kb+"/import-review",req,uid())
    assert status==200,(status,data)
    task,path,report=impact(lab,create(lab,data["change"]))
    report_ids={x["id"] for x in report["changedRows"]}
    assert len(report_ids)==2 and report["canPublish"] and len(report["affectedCases"])==2
    assert lab.rt.api("GET",kb+"/chunks")[1]["total"]==count
    assert set(published(lab,path,report)["changedItems"])==report_ids
    page=lab.rt.api("GET",kb+"/chunks")[1]
    assert page["total"]==count+2 and page["revision"]==2
    for key in report_ids:
        assert lab.rt.api("GET",kb+"/chunks/"+key)[1]["source"]=="换货政策.csv"
    old=lab.rt.api("GET",kb+"/chunks?kind=faq")[1]
    assert old["total"]==min(count,6000)
    return page["total"]


def main():
    t=time.monotonic()
    with Lab(seed=False) as lab:
        cases=limits(lab)
        print("边界校验通过",cases,flush=True)
        totals=ordinary(lab)
        print("6000 次单条 FAQ 与 13 批表格导入通过",totals,flush=True)
    shared=[]
    for n in (1499,9999):
        with Lab(seed=False) as lab:
            shared.append(protected(lab,n))
    print(json.dumps(dict(ordinary=totals,protected=shared,limits=cases,elapsed=round(time.monotonic()-t,2))))


if __name__=="__main__":
    main()

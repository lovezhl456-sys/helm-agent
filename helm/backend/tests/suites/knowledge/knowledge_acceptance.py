"""知识库导入、编辑、混合检索、来源与故障验收，仅写隔离库。"""
import argparse
import base64
import io
import json
import zipfile
from pathlib import Path
from tests.support.runtime_support import Runtime, ROOT, request_of


def xlsx():
    stream = io.BytesIO()
    xmlns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml", '<workbook '+xmlns+' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="规定" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml", '<sst '+xmlns+'><si><t>渠道</t></si><si><t>规则</t></si><si><t>银联</t></si></sst>')
        z.writestr("xl/worksheets/sheet1.xml", '<worksheet '+xmlns+'><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row><row r="3"><c r="A3" t="s"><v>2</v></c><c r="B3" t="inlineStr"><is><t>原路退回</t></is></c></row></sheetData></worksheet>')
    return {"filename":"渠道.xlsx","data":base64.b64encode(stream.getvalue()).decode()}


def verify(binary, unavailable=False):
    runtime=Runtime(binary)
    runtime.extra_env["MODEL_UI_KNOWLEDGE_RUNTIME"]="/nonexistent" if unavailable else str(ROOT/"target/knowledge-runtime")
    runtime.start()
    def call(method,url,body=None,status=200):
        code,data=runtime.api(method,"/knowledge-bases"+url,body)
        assert code==status,(code,data,url)
        return data
    try:
        lib=call("POST","",{"name":"售后退款"},201)
        path="/"+lib["id"]
        def revision():
            return call("GET",path)["revision"]
        def faq(q,a):
            return call("POST",path+"/faqs",{"revision":revision(),"question":q,"answer":a},201)["id"]
        def search(q,k=3):
            return call("POST",path+"/search",{"query":q,"topK":k})["hits"]
        faq_id=faq("退款到账时间","审核后一般三个工作日到账。")
        if unavailable:
            assert call("POST",path+"/search",{"query":"退款"},503)["error"]["code"]=="SEMANTIC_UNAVAILABLE"
            return {"modelUnavailable":"503 SEMANTIC_UNAVAILABLE"}
        faq("门店营业时间","每天 09:00 开门。")
        file={"filename":"退款政策.csv","data":base64.b64encode('渠道,规则,天数\r\n微信支付,"退回,原账户",3\r\n线下现金,柜台办理,1\r\n'.encode()).decode()}
        preview=call("POST","/preview",file)
        assert preview["columns"]==["渠道","规则","天数"] and preview["preview"][0]["original"]["规则"]=="退回,原账户"
        mapping={"search":["渠道","规则"],"display":["渠道","天数"],"metadata":["渠道"]}
        call("POST",path+"/import",{**file,"mapping":{**mapping,"search":["无此列"]},"revision":revision()},400)
        call("POST",path+"/import",{**file,"mapping":mapping,"revision":revision()})
        call("POST",path+"/import",{**file,"mapping":mapping,"revision":revision()},409)
        xfile=xlsx()
        assert call("POST","/preview",xfile)["preview"][0]["line"]==3
        call("POST",path+"/import",{**xfile,"mapping":{"search":["渠道"],"display":["规则"],"metadata":[]},"revision":revision()})
        query="钱什么时候回来"
        hits=search(query)
        assert hits and hits[0]["id"]==faq_id and hits[0]["keywordScore"]==0 and hits[0]["semanticScore"]>0,hits
        direct=search("退款到账时间")[0]
        assert direct["keywordScore"]>0 and direct["semanticScore"]>0
        assert abs(direct["score"]-direct["keywordScore"]*.45-direct["semanticScore"]*.55)<.0001
        exact=search("微信支付")
        assert exact[0]["source"]=="退款政策.csv" and exact[0]["line"]==2 and exact[0]["metadata"]["渠道"]=="微信支付"
        assert len({h["id"] for h in exact})==len(exact)
        run = None
        if "knowledge-check" not in binary:
            request=request_of()
            request["input"]="微信支付"
            request["graph"]["nodes"][1].update(type="knowledge",config={"libraryId":lib["id"],"query":"{{question}}","topK":"1"})
            run=runtime.create(request)
            snapshot=runtime.wait(run)
            assert snapshot["run"]["status"]=="succeeded",snapshot
            before=runtime.node(run,"p")["output"]
            assert before["knowledge"]["query"]=="微信支付" and before["hits"][0]["id"]==exact[0]["id"],before
            assert runtime.node(run,"z")["output"]["text"]==exact[0]["text"]
        original=next(r for r in call("GET",path)["chunks"] if r["id"]==exact[0]["id"])
        update={**original,"text":"微信支付五天到账","searchText":"微信支付退款到账时效","active":True}
        call("PUT",path+"/chunks/"+original["id"],update)
        call("PUT",path+"/chunks/"+original["id"],update,409)
        now=search("微信支付")[0]
        assert now["text"]=="微信支付五天到账" and "3" in exact[0]["text"]
        call("PUT",path+"/chunks/"+original["id"],{**update,"revision":now["revision"],"active":False})
        assert all(h["id"]!=original["id"] for h in search("微信支付"))
        assert search("火星卫星轨道")==[]
        replacement={**file,"mapping":mapping,"revision":revision(),"replace":True}
        assert call("POST",path+"/import",replacement,409)["error"]["code"]=="REACTIVATION_REQUIRED"
        assert not next(r for r in call("GET",path)["chunks"] if r["id"]==original["id"])["active"]
        call("POST",path+"/import",{**replacement,"confirmReactivation":True})
        assert next(r for r in call("GET",path)["chunks"] if r["id"]==original["id"])["active"]
        call("PUT",path,{"revision":revision(),"name":"售后 FAQ"})
        assert call("GET","?q=FAQ")["items"][0]["id"]==lib["id"]
        call("DELETE",path,{"revision":revision()})
        call("GET",path,status=404)
        if run:
            # 同名新库、同名文件和同一行号不得绑定到历史记录。
            new=call("POST","",{"name":lib["name"]},201)
            newer="/"+new["id"]
            call("POST",newer+"/import",{**file,"mapping":mapping,"revision":new["revision"]})
            same=next(r for r in call("GET",newer)["chunks"] if r["source"]==original["source"] and r["line"]==original["line"])
            assert same["id"]!=original["id"]
            call("GET",path+"/chunks/"+original["id"],status=404)
            runtime.end()
            runtime.start()
            assert before==runtime.node(run,"p")["output"]
            status,trace=runtime.api("GET",f"/request-logs/{run}")
            assert status==200 and run in json.dumps(trace),trace
        return {"historicNodeSnapshotAfterLibraryRemoved":bool(run),"model":"BGE-small-zh-v1.5 ONNX INT8","synonym":{"question":query,**{k:hits[0][k] for k in ("title","keywordScore","semanticScore","cosine","score")}},"exactAndSemanticScore":direct["score"],"noMatch":[],"xlsxSourceRow":3,"csvSourceRow":2}
    finally:runtime.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser();parser.add_argument("binary",nargs="?",default="deploy/java-test-service.sh")
    args=parser.parse_args()
    print(json.dumps({**verify(args.binary),**verify(args.binary,True)},ensure_ascii=False))

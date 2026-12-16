"""函数管理黑盒验收。使用隔离 SQLite、回环模型替身和系统 Python 沙箱。"""
import json
import sys
import uuid
from runtime_support import Mock, Runtime, request_of

def schema(fields):
    return {"type":"object","properties":fields,"required":list(fields)}
INPUTS=schema({"rows":{"type":"array","items":schema({"eligible":{"type":"boolean"},"amount":{"type":"integer"}})}})
OUTPUTS=schema({"amount":{"type":"integer"}})
ROWS=[{"eligible":True,"amount":20},{"eligible":True,"amount":30},{"eligible":False,"amount":10}]
DRAFT={"name":"退款求和","code":"import pandas as pd\ndef main(inputs):\n    rows=pd.DataFrame(inputs['rows'])\n    total=rows.loc[rows['eligible'],'amount'].sum()\n    return {'amount':int(total)}","inputSchema":INPUTS,"outputSchema":OUTPUTS}

def run(binary,include_graph):
    mock=Mock()
    rt=Runtime(binary,mock)
    try:
        rt.start()
        def api(method,path,body=None,want=200):
            got,resp=rt.api(method,path,body)
            assert got==want,(path,got,resp)
            return resp
        def test(d,input_,want=200):
            return api("POST","/functions/test",{"draft":d,"input":input_},want)
        def publish(rev,want=200):
            return api("POST",path+"/publish",{"revision":rev},want)
        def save(d,rev,want=200):
            return api("PUT",path,{"draft":d,"revision":rev},want)
        def execute(ver):
            req=request_of()
            mid=req["graph"]["nodes"][1]
            mid.update(type="function",config={"functionId":key,"functionVersion":str(ver),"bindings":{"rows":{"source":"literal","value":ROWS}}})
            req["graph"]["nodes"][-1]["config"]={"template":"{{result.amount}}"}
            run=rt.create(req)
            snap=rt.wait(run)
            assert snap["run"]["status"]=="succeeded",snap
            return snap["outputs"][0]["text"],run
        env=api("GET","/functions/runtime"); assert env["available"] and "pandas" in env["packages"]
        mock.text=json.dumps(DRAFT,ensure_ascii=False)
        d=api("POST","/functions/generate",{"modelId":"deepseek/deepseek-flash","prompt":"根据可退明细算出退款金额，返回 amount。"})
        assert d["draft"]==DRAFT and len(mock.posts)==1
        assert api("GET","/functions")["items"]==[]
        assert test(d["draft"],{"rows":ROWS})["result"]=={"amount":50}
        key=str(uuid.uuid4()); path="/functions/"+key
        first=api("POST","/functions",{"id":key,"draft":d["draft"]},201)
        assert api("POST","/functions",{"id":key,"draft":d["draft"]},201)==first
        p1=publish(first["revision"]); assert p1["latestVersion"]==1
        assert publish(p1["revision"])==p1 and publish(first["revision"])==p1
        v1=api("GET",path+"/versions/1")
        assert v1["definition"]==DRAFT
        v2=dict(DRAFT,code=DRAFT["code"].replace("int(total)","int(total)+5"))
        changed=save(v2,p1["revision"])
        assert save(dict(v2,name="已过期"),p1["revision"],409)["error"]["code"]=="FUNCTION_CONFLICT"
        p2=publish(changed["revision"]); assert p2["latestVersion"]==2
        assert [v["version"] for v in api("GET","/functions")["items"][0]["versions"]]==[2,1]
        assert api("GET",path+"/versions/1")==v1
        assert test(v2,{"rows":ROWS})["result"]=={"amount":55}
        assert test(v2,{},422)["error"]["path"]=="input.rows"
        assert test(v2,{"rows":ROWS,"stale":1},422)["error"]["path"]=="input.stale"
        assert test(dict(v2,code="def main(inputs): return {'amount':'55'}"),{"rows":ROWS},422)["error"]["path"]=="result.amount"
        bad=save(dict(v2,code="def main(: pass"),p2["revision"])
        assert publish(bad["revision"],422)["error"]["code"]=="FUNCTION_ERROR"
        assert api("GET",path)["latestVersion"]==2
        if include_graph:
            one,req1=execute(1);two,req2=execute(2)
            assert (one,two)==("50","55"),(one,two)
            detail=rt.node(req1,request_of()["graph"]["nodes"][1]["id"])
            assert detail["output"]["functionCall"]["version"]==1,detail.keys()
        limit=test(dict(v2,code="def main(inputs):\n    import time\n    time.sleep(20)"),{"rows":ROWS},422)
        assert limit["error"]["code"]=="FUNCTION_TIMEOUT",limit
        print("函数管理、模型生成预览（替身）、pandas 试算、发布、冲突、旧版本、字段错误和超时通过"+("，画布 v1/v2 返回 50/55" if include_graph else ""))
    finally:
        try:rt.close()
        finally:mock.close()

if __name__=="__main__":run(sys.argv[1], "--management-only" not in sys.argv)

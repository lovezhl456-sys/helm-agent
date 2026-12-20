"""从真正的运行入口覆盖带类型的字段、模型结构校验、旧 JSON 和请求回放。"""
import copy
import json
from tests.support.runtime_support import Mock, Runtime

def sample():
    def obj(properties):
        return {"type":"object","properties":properties,"required":list(properties),"additionalProperties":False}
    schema=obj({"eligible":{"type":"boolean"},"lines":{"type":"array","items":obj({"amount":{"type":"number"}})}})
    def node(id,kind,cfg):
        return {"id":id,"name":id,"type":kind,"x":0,"y":0,"config":cfg}
    nodes=[
        node("input","start",{}),node("base","variable",{"key":"policy","value":"RULE-7"}),
        node("model","llm",{"instruction":"规则 {{nodes.base.vars.policy}}","template":"订单 {{nodes.input.question}}","modelId":"openai/gpt-6.2-sol","format":"structured","outputSchema":schema}),
        node("choose","branch",{"field":"nodes.model.structured.eligible","operator":"equals","match":"true"}),
        node("yes","end",{"template":"{{nodes.model.structured.lines.0.amount}}"}),node("no","end",{"template":"人工复核"})]
    edges=[("input","next","base"),("base","next","model"),("model","next","choose"),("choose","yes","yes"),("choose","no","no")]
    return {"input":"A1024","graph":{"name":"字段回归","version":1,"nodes":nodes,"edges":[{"id":str(i),"from":a,"port":b,"to":c} for i,(a,b,c) in enumerate(edges)]}}

def main():
    model=Mock()
    service=Runtime("deploy/java-test-service.sh",model)
    try:
        service.start()
        req=sample()
        model.text='{"eligible":true,"lines":[{"amount":50}]}'
        run=service.create(req)
        snap=service.wait(run)
        assert snap["run"]["status"]=="succeeded",snap.get("error")
        assert snap["outputs"]==[{"id":"yes","name":"yes","text":"50","value":50}],snap["outputs"]
        _,sent,_=model.posts[-1]
        assert sent["response_format"]["type"]=="json_schema" and "RULE-7" in sent["messages"][0]["content"] and "A1024" in sent["messages"][1]["content"]
        count=len(model.posts)
        assert service.node(run,"model")["output"]["structured"]["eligible"] is True
        assert service.api("GET","/request-logs/"+run)[0]==200 and count==len(model.posts)
        for content,path in [('{"eligible":true}',"$.lines"),('{"eligible":true,"lines":[{"amount":"50"}]}',"$.lines[0].amount"),("not JSON","$")]:
            model.text=content
            run=service.create(req); bad=service.wait(run)
            error=service.node(run,"model")["node"]["error"]
            assert bad["run"]["status"]=="failed" and error["path"]==path,(bad,error)
            assert not bad["outputs"]
        req=copy.deepcopy(req)
        llm=req["graph"]["nodes"][2]["config"]
        llm["outputSchema"]["required"]=["eligible"]
        model.text='{"eligible":false}'
        run=service.create(req);snap=service.wait(run)
        assert snap["run"]["status"]=="succeeded" and snap["outputs"][0]["id"]=="no",snap.get("error")
        assert model.posts[-1][1]["response_format"]["type"]=="json_object"
        llm["outputSchema"]["properties"]["lines"]["items"]["properties"]["amount"]={"type":"integer"}
        model.text='{"eligible":true,"lines":[{"amount":50.0}]}'
        integer=service.wait(service.create(req))
        assert integer["run"]["status"]=="succeeded" and integer["outputs"][0]["value"]==50
        print("结构化模型通过，含原生约束、可选字段、嵌套数组、来源变量、布尔分支、三种错误与只读回放。")
    finally:
        service.close()
        model.close()

if __name__=="__main__":
    main()

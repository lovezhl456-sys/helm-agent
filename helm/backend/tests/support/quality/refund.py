"""为回环查单接口、售后知识和退款流程准备同一组输入。"""
from tests.support.identity import uid
from tests.support.runtime_support import request_of


def provision(lab):
    def add(path, body):
        code,item=lab.rt.api("POST",path,body,uid())
        assert code==201,(path,code,item)
        return item
    lib=add("/knowledge-bases",{"name":"退货与退款","tags":["售后"]})
    add("/knowledge-bases/"+lib["id"]+"/faqs",dict(revision=lib["revision"],question="退款",answer="受理并不等于到账",tags=["退款"]))
    api=uid()
    fields=[dict(name="state",type="string",path="displayState",required=True),
            dict(name="operationId",type="string",path="operationId",required=True)]
    definition=dict(name="查询退款进度",method="GET",url=lab.model.url+"/lookup",timeoutMs=3000,auth={"mode":"none"},
                    inputs=[dict(name="order",type="string",target="order",**{"in":"query"})],outputs=fields)
    add("/http-apis",dict(id=api,definition=definition))
    graph=request_of()["graph"]
    graph["name"]="查询单笔退款"
    graph["nodes"][1].update(type="api",name="退款回执",config={"apiId":api,"bindings":{"order":{"source":"literal","value":"ORDER-17"}}})
    graph["nodes"][-1]["config"]={"template":"退款状态 {{apiResult.state}}"}
    flow=add("/workflows",{"graph":graph})
    lab.agent=lab.new_agent(dict(libraries=[lib["id"]],contentTags=["退款"],flows=[
        dict(workflowId=flow["id"],intent="refund",description="查询订单退款状态",priority=1)]))
    lab.model.intent="refund"
    lab.release=lab.register(lab.agent)
    fields[0]["path"]="status"
    return api,fields,flow["id"]

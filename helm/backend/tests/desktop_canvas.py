"""010 复杂画布与执行记录。临时业务图在两处调用同一个检查流程，只让第二次核验降级。"""
import json

from agent_preprocessors import check_api, node, edge
from agent_workspace import graph, references
from quality_support import Lab, uid


def prepare(lab):
    def api(*args):
        return check_api(lab,*args)
    def create(g):
        return api("POST","/workflows",dict(graph=g),201,uid())
    child=graph("同源凭证核查","{{text}}")
    language=node("receipt","llm",dict(instruction="核查每一份凭证",template="{{question}}",format="structured",
        outputSchema=dict(type="object",properties=dict(state={"type":"string"}),required=["state"],additionalProperties=False),
        onError=dict(mode="reply",text="本份凭证没有核实，请补充申请时间。")))
    language.update(x=260,y=0,name="核实凭证")
    child["nodes"].append(language)
    child["nodes"][1]["x"]=520
    child["edges"]=[edge("in","receipt"),edge("receipt","out")]
    saved=create(child)
    parent=references("两份凭证分开核实",saved["id"])
    parent["nodes"][-1]["config"]["inputTemplate"]="第一份凭证"
    parent["nodes"][-1]["x"]=260
    parent["nodes"][1]["x"]=2500
    other=node("again","flowSlot",dict(workflowId=saved["id"],inputTemplate="第二份凭证"))
    other.update(x=1400,y=0,name="第二次调用")
    parent["nodes"].append(other)
    parent["edges"]=[edge("in","call"),edge("call","again"),edge("again","out")]
    middle=create(parent)
    agent=lab.new_agent(dict(name="同一来源的两次复核",flows=[
        dict(workflowId=middle["id"],intent="refund",description="核实两份退款凭证",priority=10)]))
    lab.model.intent="refund"
    lab.model.answers["核查每一份凭证"]=lambda req:({"state":"已核实"} if "第一份" in req["messages"][-1]["content"] else "格式错误")
    root="/agents/"+agent
    info=api("GET",root)
    main=api("GET","/workflows/"+info["workflowId"])
    session=api("POST",root+"/sessions",dict(id=uid()),201)
    turn=api("POST",root+"/sessions/"+session["id"]+"/turns",dict(id=uid(),message="核实两份凭证"),202)
    snap=lab.rt.wait(turn["runId"])
    assert snap["run"]["status"]=="succeeded",snap["error"]
    assert "没有核实" in snap["outputs"][0]["text"],snap["outputs"]
    nodes=main["graph"]["nodes"]
    def ids(kind):
        return [n["id"] for n in nodes if n["config"].get("origin",{}).get("workflowId")==saved["id"] and n["type"]==kind]
    assert len(ids("flowInput"))==len(ids("llm"))==2
    first,second=ids("llm")
    assert not lab.rt.node(turn["runId"],first)["output"].get("degradation")
    assert lab.rt.node(turn["runId"],second)["output"]["degradation"]["mode"]=="reply"
    sample=create(dict(graph("从售后示例新建","原始"),sourceScene="support"))
    for path in ["/catalog/workflows/items?cards=true&","/workflows?"]:
        def lookup(kind):
            return {i["id"]:i for i in api("GET",path+"kind="+kind)["items"]}
        assert sample["id"] in lookup("business")
        assert lookup("sample")[sample["id"]]["sourceScene"]=="support"
        assert main["id"] in lookup("main")
        assert len(lookup("agentTemplate"))==1
        assert not api("GET",path+"kind=sample&type=agent")["items"]
    return dict(workflowId=main["id"],sourceId=saved["id"],agentId=agent,sessionId=session["id"],
                inputs=ids("flowInput"),first=first,second=second,runId=turn["runId"],revision=main["revision"],sample=sample["id"])


if __name__=="__main__":
    with Lab(seed=False) as lab:
        print(json.dumps(prepare(lab)))

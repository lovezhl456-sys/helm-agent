"""010 AC033 共享函数两位引用方独立采用。仅写入 Lab 临时库，所有实验标识和流量均为本次生成的测试会话。"""
from tests.support.agent_workspace import graph
from tests.support.quality.knowledge import asset
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.standards import publish, policy
from tests.support.quality.repairs import create, until
from tests.support.quality.experiments import approve, effect, upstream


def provision(lab):
    def api(method,path,body=None):
        return asset(lab,method,path,body)
    f=uid()
    fp="/functions/"+f
    def definition(value):
        return dict(name="定额计算",code=f"def main(inputs): return {{'v':{value}}}",
                    inputSchema={"type":"object","properties":{},"required":[]},
                    outputSchema={"type":"object","properties":{"v":{"type":"integer"}},"required":["v"]})
    draft=api("POST","/functions",dict(id=f,draft=definition(1)))
    pub=api("POST",fp+"/publish",dict(revision=draft["revision"]))
    business=graph("定额核验","{{result.v}}")
    business["nodes"].insert(1,dict(type="function",id="calc",name="定额计算",x=190,y=0,
        config=dict(functionId=f,functionVersion="1",bindings={})))
    business["edges"][0]["to"]="calc"
    business["edges"].append(dict(id="b",port="next",to="out",**{"from":"calc"}))
    wf=api("POST","/workflows",dict(graph=business))["id"]
    def new(name):
        agent=lab.new_agent(dict(name=name,flows=[dict(workflowId=wf,intent="refund",description="退款金额",priority=2)]))
        return agent,lab.register(agent)
    lab.agent,lab.release=new("门店甲")
    other,baseline=new("门店乙")
    draft=api("PUT",fp,dict(revision=pub["revision"],draft=definition(2)))
    v2=api("POST",fp+"/publish",dict(revision=draft["revision"]))
    assert v2["latestVersion"]==2
    lab.model.intent="refund"
    publish(lab)
    policy(lab,repairMode="auto",gates=[dict(itemId="refund",mode="observe")])
    lab.model.answers["回归评测"]={"scores":[dict(itemId="refund",status="pass",reason="核对返回值")]}
    return f,other,baseline


def run():
    with Lab(seed=False) as lab:
        f,other,baseline=provision(lab)
        def refs():
            return asset(lab,"GET","/resource-impact/functions/"+f)["references"]["items"]
        def lanes():
            return {(r["agentId"],r["lane"]):str(r["version"]) for r in refs() if r["agentId"]}
        def value(agent,expect,**kwargs):
            outcome=lab.wait(lab.turn("退款",agentId=agent,**kwargs)["runId"])
            assert outcome["request"]["status"]=="succeeded"
            call=next(x for x in outcome["calls"] if x["type"]=="function")
            assert call["result"]["v"]==expect,call
            return outcome["request"]["runId"]
        assert lanes()[(lab.agent,"stable")]==lanes()[(other,"stable")]=="1"
        row=next(r for r in refs() if r["lane"]=="stable" and r["agentId"]==lab.agent)
        assert row["indirect"] and row["releaseId"]==lab.release
        original=value(lab.agent,1)
        value(other,1)
        req=create(lab,dict(objectKind="python",fieldPath="functionVersion",nodeId=row["nodeId"],resourceId=f,after=2),cases=[dict(runId=original)])
        job=until(lab,"/repairs/"+req["repairId"],{"completed"})
        batch=lab.call("GET","/replays/"+job["batchIds"][0])
        gate=lab.call("GET","/gates/"+job["gateId"])
        assert batch["status"]=="completed" and gate["decision"]=="pass"
        cfg=dict(routingMode="upstream",groupMapping={"control":"A","trial":"B"},stages=[dict(targetBps=500,metrics=[dict(metricId="successRate",absoluteLimit=95)]),dict(targetBps=10000)],
            gateId=job["gateId"],candidateId=job["candidateId"],baselineReleaseId=lab.release)
        exp=lab.call("POST","/agents/"+lab.agent+"/experiments",cfg)["experimentId"]
        effect(lab,exp,approve(lab,exp),1)
        assert lanes()[(lab.agent,"experiment")]=="2"
        value(lab.agent,1,**upstream(exp,"control"));value(lab.agent,2,**upstream(exp,"trial"))
        effect(lab,exp,approve(lab,exp),2)
        current=lanes()
        assert current[(lab.agent,"stable")]=="2" and current[(lab.agent,"rollback")]=="1" and current[(other,"stable")]=="1",current
        value(lab.agent,2);value(other,1)
        assert any(r["releaseId"]==baseline and r["lane"]=="stable" for r in refs())
        print("两位 Agent 先用 v1，甲独立回归、实验和采用 v2，甲可回退 v1，乙稳定版与实际返回均保留 v1。")


if __name__=="__main__":run()

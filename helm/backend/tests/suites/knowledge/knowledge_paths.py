"""009 QC-09。两个受影响子图、一个按标签排除子图、仅 B 使用的第二个 Agent 及中途新增引用。"""
from tests.support.agent_workspace import graph
from tests.support.quality.knowledge import asset, edit, impact, library, prepare, published
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.standards import policy
from tests.support.quality.repairs import create, until
from tests.support.quality.experiments import approve, effect, upstream
from tests.support.runtime_support import await_value


def run():
    with Lab(seed=False) as lab:
        key,path,old=library(lab,"共享售后","原政策")
        asset(lab,"PUT",path+"/chunks/"+old["id"],dict(old,tags=["售后"]))
        old=asset(lab,"GET",path+"/chunks/"+old["id"])
        def child(name,tag):
            g=graph(name,"{{text}}")
            g["nodes"].append(dict(id="kb",type="knowledge",x=100,y=120,name="查政策",
                    config=dict(libraryId=key,query="{{question}}",topK="3",contentTags=[tag])))
            g["edges"]=[{"id":a+b,"port":"next","from":a,"to":b} for a,b in [("in","kb"),("kb","out")]]
            return g
        def flow(g):
            return asset(lab,"POST","/workflows",dict(graph=g))["id"]
        def ask(intent,**extra):
            lab.model.intent=intent
            turn=lab.turn("退款",session=uid(),**extra)
            state=lab.wait(turn["runId"])
            assert state["request"]["status"]=="succeeded",state["request"]
            return turn,[h["text"] for c in state["calls"] if c["targetId"]==key for h in c["result"]["hits"]]
        def proposal():
            data=edit(key,old,"新政策")
            data["after"]["tags"]=["退款"]
            return impact(lab,create(lab,data))
        flows=[dict(workflowId=flow(child(title,tag)),intent=intent,description=title,priority=i+1)
               for i,(title,tag,intent) in enumerate([("售后","售后","support"),("退款","退款","exchange"),("配送","配送","delivery")])]
        prepare(lab,dict(name="两条售后路径",flows=flows))
        primary=(lab.agent,lab.release)
        assert ask("support")[1]==["原政策"]
        _,blocked,partial=proposal()
        paths=partial["results"][0]["pathCoverage"]
        assert not partial["canPublish"] and len(paths)==3
        assert len(partial["results"][0]["missingPaths"])==1
        assert next(p for p in paths if p["excluded"])["workflowId"]==flows[2]["workflowId"]
        assert not any(p["direct"] for p in partial["references"][0]["paths"])
        published(lab,blocked,partial,409)
        assert ask("exchange")[1]==[]
        _,previous,ready=proposal()
        assert ready["canPublish"]
        # 第二个 Agent 的稳定版没有引用，只有它的实验版会检索。
        base=flow(graph("候选专用","初始"))
        prepare(lab,dict(name="候选引用",flows=[dict(workflowId=base,intent="exchange",description="退款",priority=1)]))
        secondary=(lab.agent,lab.release)
        turn,_=ask("exchange")
        revised=asset(lab,"PUT","/workflows/"+base,dict(revision=1,graph=child("候选专用","退款")))
        job=create(lab,dict(objectKind="workflow",resourceId=base,fieldPath="workflowRevision",
                            after=revised["revision"]),cases=[dict(runId=turn["runId"])])
        task=until(lab,"/repairs/"+job["repairId"],{"completed"})
        cfg=dict(routingMode="upstream",groupMapping={"control":"A","trial":"B"},
                 stages=[dict(targetBps=500),dict(targetBps=10000)],gateId=task["gateId"],
                 candidateId=task["candidateId"],baselineReleaseId=lab.release)
        exp=lab.call("POST","/agents/"+lab.agent+"/experiments",cfg)["experimentId"]
        effect(lab,exp,approve(lab,exp),1)
        assert lab.call("GET",previous+"/impact")["stale"]
        published(lab,previous,ready,409)
        candidate,_=ask("exchange",**upstream(exp,"trial"))
        assert candidate["releaseId"]!=lab.release
        lab.agent,lab.release=primary
        _,route,checks=proposal()
        assert checks["canPublish"] and {r["releaseId"] for r in checks["references"]}=={primary[1],candidate["releaseId"]}
        prepare(lab,dict(libraries=[key]))
        added=(lab.agent,lab.release)
        published(lab,route,checks,409)
        lab.agent,lab.release=primary
        _,route,ok=proposal()
        assert ok["canPublish"] and len(ok["batchIds"])==3
        published(lab,route,ok)
        assert ask("exchange")[1]==["新政策"] and ask("support")[1]==[]
        lab.agent,lab.release=secondary
        assert ask("exchange",**upstream(exp,"trial"))[1]==["新政策"]
        policy(lab,riskRules=[dict(itemId="refund",evidenceType="rule",condition=dict(keyword="严重风险"),action="rollback")])
        event=lab.turn("严重风险",session=uid(),**upstream(exp,"trial"))
        lab.wait(event["runId"])
        await_value(lambda:lab.call("GET","/experiments/"+exp),lambda e:e["status"]=="rolled_back")
        lab.agent,lab.release=added
        assert ask("exchange")[1]==["新政策"]
        lab.agent,lab.release=primary
        assert ask("exchange")[1]==["新政策"]
        print("两条子图实例和一个标签排除、仅 B 引用、中途新增引用、三方重跑统一发布、单个 Agent 回滚不改变共享政策，均通过。")


if __name__=="__main__":
    run()

"""创建实验、申请流量、确认生效和构造上游分组。"""
from tests.paths import QUALITY_FIXTURES
import json
from tests.support.identity import uid
from tests.support.quality.standards import publish
from tests.support.runtime_support import human_graph, request_of




def create(lab, routing="upstream", stages=None):
    from tests.support.quality.admission import qualified
    publish(lab)
    lab.wait(lab.turn(session=uid())["runId"])
    g = qualified(lab)
    config = json.loads((QUALITY_FIXTURES/"traffic.json").read_text())
    cfg = {"candidateId":g["candidateId"], "baselineReleaseId":lab.release,
           "gateId":g["gateId"],"routingMode":routing,**config}
    if stages is not None:
        cfg["stages"]=stages
    url = f"/agents/{lab.agent}/experiments"
    lab.call("POST",url,{**cfg, "candidateId":uid()},code=409)
    exp=lab.call("POST",url,cfg)
    assert exp["activeBps"]==0
    return exp["experimentId"],g


def approve(lab, exp, decision="approve"):
    url = f"/experiments/{exp}"
    r = lab.call("GET",url)
    stage = next(s for s in r["stages"] if s["stageId"]==r["nextStageId"])
    body={"stageId":r["nextStageId"], "fromBps":r["activeBps"], "targetBps":stage["targetBps"],
          "expectedRevision":r["revision"],"reportDigest":r["reportDigest"]}
    item=lab.call("POST",url+"/approvals",body)
    revision = lab.call("GET",url)["revision"]
    route = "/approvals/"+item["approvalId"]+"/decisions"
    dec = {"decision":decision,"reason":"隔离验收","expectedRevision":item["revision"],
           "experimentRevision":revision}
    approved=lab.call("POST",route,dec)
    replayed=lab.call("POST",route,dec)
    assert replayed.get("effectId")==approved.get("effectId")
    lab.call("POST",route,{**dec,"decision":"approve" if decision=="reject" else "reject"},code=409)
    return approved


def effect(lab, exp, approval, rev):
    url = f"/experiments/{exp}/effects"
    b = {"eventId":uid(),"effectId":approval["effectId"], "stageId":approval["stageId"],
         "sourceRevision":rev, "targetBps":approval["targetBps"],"occurredAt":"2026-12-11T02:00:00Z"}
    lab.call("POST",url,b,code=403)
    x=lab.call("POST",url,b,source=True)
    assert x["applied"],x
    return b


def upstream(exp,arm,rev=1):
    return {"upstreamGroup":{"experimentId":exp,"groupKey":arm,"sourceRevision":rev}}


def setup_write(lab):
    from tests.support.agent_workspace import graph
    api=uid()
    definition={"name":"隔离退款写入","url":lab.model.url+"/write","method":"POST","auth":{"mode":"none"},
        "inputs":[{"name":"operationId","in":"body","type":"string","target":"operationId"}],
        "outputs":[{"name":"status","type":"string","path":"status"}]}
    code,result=lab.rt.api("POST","/http-apis",{"id":api,"definition":definition})
    assert code==201,result
    flow=graph("待回执的退款","{{apiResult.status}}")
    flow["nodes"].append({"id":"pay","type":"api","x":100,"y":100,"config":{"apiId":api,
                    "bindings":{"operationId":{"source":"literal","value":"REFUND-1"}}}})
    flow["edges"]=[{"id":a+"_"+b,"port":"next","from":a,"to":b} for a,b in [("in","pay"),("pay","out")]]
    manual=human_graph()["graph"]
    pause=request_of()["graph"]
    pause["edges"][0]["breakpoint"]={"mode":"always"}
    routes=[]
    for i,(graph,intent,keyword) in enumerate([(flow,"write","只办一笔"),(manual,"manual","等待人工"),(pause,"paused","暂停连线")]):
        graph["name"]=keyword
        code,saved=lab.rt.api("POST","/workflows",{"graph":graph},uid())
        assert code==201,saved
        routes.append({"workflowId":saved["id"],"intent":intent,"priority":10+i,
                "description":keyword,"rule":{"kind":"rule","priority":90+i,"field":"question",
                "op":"contains","value":keyword}})
    lab.agent=lab.new_agent({"flows":routes})
    lab.release=lab.register(lab.agent)
    return api

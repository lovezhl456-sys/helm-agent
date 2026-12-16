"""用隔离 HTTP 服务生成真实 API 流水，逐项核验从误答到回滚的关联。"""
import json, time
from quality_support import Lab, uid, stamp
from urllib.parse import urlencode
from runtime_support import await_value, request_of
from quality_us2 import policy, publish, end
from quality_us4 import until, decision
from quality_us7 import approve, effect, upstream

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

def run():
    with Lab(seed=False) as lab:
        api,fields,flow=provision(lab)
        publish(lab)
        policy(lab,repairMode="confirm",inspection={"idleSec":900,"sampleBps":10000},
               replayTargets=[{"resourceId":api,"revision":1,"access":"read"}],
               gates=[{"itemId":"refund","mode":"must"}],
               outcomeMappings=[{"actionType":"refund","targetId":api,"operationIdPath":"operationId",
                    "statusPath":"response.status","allowedSources":["node","callback"],
                    "statusMap":{"accepted":"pending","credited":"succeeded","refused":"failed"}}])
        def entries(key):return lab.call('GET','/'+key+'?agentId='+lab.agent)['items']
        def answer(req):
            return "已受理" if "accepted" in req["messages"][-1]["content"] else "已到账"
        lab.model.answers["根据退款实际状态"]=answer
        phrase="退款一直没来"
        path=f"/agents/{lab.agent}/sessions/{uid()}/turns"
        body=dict(message="订单 A1024 "+phrase,turnId=uid(),userId="U17",channel="support",occurredAt=stamp())
        def submit():
            return lab.call("POST",path,body,source=True)
        def find(source):
            code,rows=lab.rt.api("GET","/request-logs?"+urlencode(dict(agentId=lab.agent,source=source,q=phrase)))
            assert code==200,(code,rows)
            return rows["items"]
        turn=submit()
        original=lab.wait(turn["runId"])
        before=len(lab.model.reads)
        assert submit()["runId"]==turn["runId"]
        assert len(lab.model.reads)==before
        records=find("online")
        assert len(records)==1 and records[0]["runId"]==turn["runId"] and records[0]["releaseId"]==lab.release
        assert original["request"]["status"]=="succeeded",original["request"]
        assert original["request"]["outputs"][0]["text"]=="已到账",original["request"]["outputs"]
        assert {"api","knowledge","llm"}<={c["type"] for c in original["calls"]},[c["type"] for c in original["calls"]]
        call=next(c for c in original["calls"] if c["type"]=="api")
        assert call["origin"]["workflowId"]==flow and call["result"]["mapped"]["state"]=="credited"
        assert call["result"]["response"]["status"]=="accepted" and call["operationId"]=="REFUND-1"
        assert entries('requests')[0]['runId']==turn['runId']
        lookup=lab.call("GET","/requests?agentId="+lab.agent+"&operationId=REFUND-1")
        assert [r["runId"] for r in lookup["items"]]==[turn["runId"]]
        outcome=await_value(lambda:entries("outcomes"),lambda rows:rows and rows[0]["status"]=="pending")[0]
        assert outcome["runId"]==turn["runId"]
        lab.model.answers["会话深检"]={"findings":[{"runId":turn["runId"],"itemId":"refund","status":"fail",
                  "nodeId":call["nodeId"],"reason":"将退款申请受理误报为已到账","evidence":[{"callId":call["callId"]}]}]}
        lab.model.answers["工作流归因"]={"rootCause":{"nodeId":call["nodeId"],"fieldPath":"outputs","summary":"接口映射读了显示状态"},
            "changes":[dict(objectKind="api",nodeId=call["nodeId"],fieldPath="outputs",after=fields)]}
        def score(req):
            output=json.loads(req["messages"][-1]["content"])["outputs"][0]["text"]
            return {"scores":[{"itemId":"refund","status":"pass" if output=="已受理" else "fail","reason":output}]}
        lab.model.answers["回归评测"]=score
        lab.call("POST",end(lab,turn),{"eventId":uid(),"lastTurnId":turn["turnId"]},source=True)
        check=await_value(lambda:entries("inspections"),lambda r:r and r[0]["status"]=="completed")[0]
        repair=await_value(lambda:entries("repairs"),bool,timeout=12)[0]
        path="/repairs/"+repair["repairId"]
        waiting=until(lab,path,{"awaiting_confirmation"})
        assert waiting["rootCause"]["runId"]==turn["runId"] and waiting["rootCause"]["nodeId"]==call["nodeId"]
        assert not waiting.get("candidateId")
        policy(lab,repairMode="auto")
        assert lab.call("GET",path)["repairMode"]=="confirm"
        decision(lab,waiting)
        finished=until(lab,path,{"completed"})
        cid=finished["candidateId"]
        batch=lab.call("GET","/replays/"+finished["batchIds"][0])
        case=lab.call("GET","/replays/"+batch["batchId"]+"/cases/"+batch["cases"][0]["caseId"])
        assert case["originalRunId"]==turn["runId"]
        assert case["baseline"]["outputs"][0]["text"]=="已到账"
        assert case["candidate"]["outputs"][0]["text"]=="已受理",case["candidate"]["outputs"]
        # 以同一段原话从请求列表定位两侧合并后的样本，确认原业务结论未被候选覆盖。
        original_row,=find("online")
        replay_row,=find("replay")
        assert original_row["inspection"]["issue"] and original_row["outcomes"][0]["status"]=="pending"
        assert replay_row["originalRunId"]==turn["runId"] and replay_row["batchId"]==batch["batchId"]
        assert replay_row["runId"]==batch["cases"][0]["caseId"]
        choices=case["candidate"]["decisions"]
        assert any(x["reason"]=="matched" and x["type"]=="knowledge" and x["resultSource"]=="history" for x in choices)
        assert any(x["reason"]=="selected" and x["type"]=="api" for x in choices)
        gate=lab.call("GET","/gates/"+batch["gateId"])
        assert gate["decision"]=="pass",gate["checks"]
        assert lab.rt.api("GET","/http-apis/"+api)[1]["outputs"][0]["path"]=="displayState"
        assert lab.call("GET",f"/agents/{lab.agent}/releases")["stableReleaseId"]==lab.release
        exp=lab.call("POST",f"/agents/{lab.agent}/experiments",dict(candidateId=cid,baselineReleaseId=lab.release,
            gateId=gate["gateId"],routingMode="upstream",groupMapping={"control":"A","trial":"B"},
            stages=[{"targetBps":500},{"targetBps":10000}]))["experimentId"]
        current=lambda:lab.call("GET","/experiments/"+exp)
        pending=approve(lab,exp)
        assert current()["activeBps"]==0
        effect(lab,exp,pending,1)
        lab.model.order_index=2
        trial=lab.turn("请查询第二笔退款",**upstream(exp,"trial"))
        real=lab.wait(trial["runId"])
        assert real["request"]["outputs"][0]["text"]=="已受理" and real["exposure"]["arm"]=="B"
        event={"eventId":uid(),"operationId":"REFUND-2","actionType":"refund","sourceVersion":2,"occurredAt":stamp(),
               "payload":{"operationId":"REFUND-2","response":{"status":"credited"}}}
        lab.call("POST",f"/agents/{lab.agent}/outcome-events",event,source=True)
        policy(lab,repairMode="confirm",riskRules=[dict(itemId="refund",evidenceType="rule",condition=dict(keyword="重复退款"),action="rollback")])
        risk=lab.turn("投诉重复退款",session=trial["sessionId"],**upstream(exp,"trial"))
        lab.wait(risk["runId"])
        rolled=await_value(current,lambda t:t["status"]=="rolled_back")
        assert rolled["activeBps"]==0
        lab.rt.end(crash=True)
        lab.rt.start()
        for sid in (trial["sessionId"],uid()):
            stable=lab.turn("继续",session=sid,**upstream(exp,"trial"))
            assert stable["releaseId"]==lab.release
            assert lab.wait(stable["runId"])["request"]["outputs"][0]["text"]=="已到账"
        assert not lab.model.writes
        return dict(agent=lab.agent,run=turn["runId"],operationId=call["operationId"],inspection=check["inspectionId"],
                    finding=finished["findingIds"][0],repair=repair["repairId"],batch=batch["batchId"],candidate=cid,gate=gate["gateId"],
                    experiment=exp,approval=pending["approvalId"],rolledBack=current()["status"],apiQueries=len(lab.model.reads),writes=0)
if __name__=="__main__":print(json.dumps(run(),ensure_ascii=False))

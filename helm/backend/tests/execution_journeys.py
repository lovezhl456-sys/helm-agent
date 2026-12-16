"""013 AC-021 与 010 AC-051 的联调样本。所有请求、审批和故障只发生在 Lab 创建的独立运行库。"""
import argparse
import contextlib
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
from urllib.parse import parse_qs, urlencode, urlsplit

from agent_preprocessors import node, edge, check_api
from agent_workspace import graph
from quality_review_control import submit, close_experiment
from quality_support import Lab, stamp, uid
from quality_us2 import end, policy
from workflow_degradation import BAD_EMOTION, GOOD_EMOTION, diagnostics
from quality_us4 import until, create
from runtime_support import ROOT, await_value, request_of

PHRASE = "退款一直没来"
RAW = "订单 A1024 " + PHRASE
BASE = "这笔订单已支付，暂时无法确认退款到账。"
A_PROMPT = "请追加追问退款申请编号。"
B_PROMPT = "业务只回传支付状态时明确无法确认退款到账，并追问退款申请编号或申请时间。"
A_REPLY = BASE + "请提供退款申请编号。"
B_REPLY = "目前只查到支付成功，不能确认退款到账。请提供退款申请编号或申请时间。"
CAUSE = "只证实支付成功，漏问退款申请编号或申请时间"
VERIFY = "核验退款申请记录是否足以确认退款"
SAFE_REPLY = "目前只查到支付成功，无法核实退款是否到账。请提供退款申请编号或申请时间，我会继续核对。"


class Payments:
    """报价、支付和退款是不同事实。这个接收器只提供查单支付回执，记录任何写尝试。"""
    def __init__(self):
        outer = self
        self.reads, self.writes = [], []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                url = urlsplit(self.path)
                if url.path in ("/practice/model-ui/examples/orders/A1024.json",
                                "/practice/model-ui/examples/orders/B2048.json"):
                    # 待审批的旧候选独立使用另一笔合成订单，不得混入 A1024 的检索结果。
                    selected="A1024" if url.path.endswith("A1024.json") else "B2048"
                    outer.reads.append(selected)
                    raw=((ROOT.parent/"frontend/examples/orders/A1024.json").read_bytes() if selected=="A1024"
                         else json.dumps({"orderId":"B2048","status":"paid"}).encode())
                    self.send_response(200)
                    self.send_header("Content-Type","application/json")
                    self.send_header("Content-Length",str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                order = parse_qs(url.query).get("orderId", [""])[0]
                if url.path != "/payments" or order not in ("A1024", "B2048"):
                    return self.send_error(400)
                outer.reads.append(order)
                result = {"orderId": order, "paymentState": "支付成功", "operationId": "PAY-" + order}
                raw = json.dumps(result, ensure_ascii=False).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                outer.writes.append(self.path)
                self.send_error(405)

            do_PUT = do_PATCH = do_DELETE = do_POST

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:" + str(self.server.server_port)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def bind(lab, payments, degraded, *, sample_order=False):
    assert lab.rt.port not in (8080,8794)
    def add(path, body):
        return check_api(lab, "POST", path, body, 201, uid())
    book = add("/knowledge-bases", {"name":"售后规则"})
    add("/knowledge-bases/"+book["id"]+"/faqs",dict(revision=book["revision"],question="退款",
        answer="支付成功不等于退款到账，请补充退款申请编号或申请时间。", tags=["退款"]))
    asset=uid()
    definition=dict(name="按订单查询支付回执",method="GET",url=payments.url+"/payments",timeoutMs=3000,auth={"mode":"none"},
                    inputs=[{"name":"orderId","type":"string","in":"query","target":"orderId","required":True}],
                    outputs=[dict(name=k,type="string",path=k,required=True) for k in ("orderId","paymentState","operationId")])
    if sample_order:
        definition.update(url=payments.url+"/practice/model-ui/examples/orders/{orderId}.json",
            inputs=[{"name":"orderId","type":"string","in":"path","target":"orderId","required":True}],
            outputs=[dict(name="orderId",type="string",path="orderId",required=True),
                     dict(name="paymentState",type="string",path="status",required=True)])
    add("/http-apis",dict(id=asset,definition=definition))
    nodes=[node("input","start"), node("extract","text",{"source":"{{question}}","operation":"orderId"}),
           node("lookup","api",dict(apiId=asset,bindings={"orderId":{"source":"variable","path":"nodes.extract.text"}}))]
    names=["接收用户问题","提取订单号","查询订单支付状态"]
    if degraded:
        nodes.extend([node("order","variable",dict(scope="session",key="order",value="{{nodes.extract.text}}")),
                      node("attempt","variable",dict(scope="session",key="lastQuestion",value="{{question}}")),
                      node("verify","llm",dict(instruction=VERIFY,template="{{question}} {{nodes.lookup.apiResult.paymentState}}",
                          format="structured",outputSchema={"type":"object","properties":{"receipt":{"type":"string"}},
                                                          "required":["receipt"],"additionalProperties":False},
                          onError={"mode":"reply","text":SAFE_REPLY}))])
        names.extend(["暂存本轮订单","暂存本轮原话","核验退款申请"])
    nodes.append(node("out","end",{"template":"订单 {{nodes.lookup.apiResult.orderId}} · {{nodes.lookup.apiResult.paymentState}}"}))
    names.append("返回已核实信息")
    for i,n in enumerate(nodes):
        n.update(x=240*i,y=110,name=names[i])
    flow=add("/workflows",dict(graph=dict(version=1,name="查询退款订单",nodes=nodes,
             edges=[edge(a["id"],b["id"]) for a,b in zip(nodes,nodes[1:])])))
    review=add("/workflows",dict(graph=graph("凭证复核","请核对退款凭证，尚未提交人工办理。")))
    config={"name":"安全结束验证" if degraded else "售后服务助手 · 隔离",
            "libraries":[book["id"]],"contentTags":["退款"],
            "flows":[dict(workflowId=flow["id"],intent="refund",priority=10,description="按订单查退款进度"),
                     dict(workflowId=review["id"],intent="review",priority=20,description="人工复核",
                          rule=dict(kind="rule",priority=100,field="question",op="contains",value="VIP"))]}
    if degraded:
        config["preprocessors"]=[r["id"] for r in check_api(lab,"GET","/workflows?kind=general")["items"]
                                 if r.get("outputKey") in ("rewrite","emotion")]
    lab.agent=lab.new_agent(config)
    info=check_api(lab,"GET","/agents/"+lab.agent)
    wf=check_api(lab,"GET","/workflows/"+info["workflowId"])
    if not degraded:
        assert (len(wf["graph"]["nodes"]),len(wf["graph"]["edges"]))==(14,17)
    lab.model.intent="refund"
    lab.release=lab.register(lab.agent)
    policy(lab,repairMode="auto",inspection={"idleSec":900,"sampleBps":10000,"riskKeywords":[]},
        replayTargets=[{"resourceId":asset,"revision":1,"access":"read"}])
    return dict(agentId=lab.agent,workflowId=info["workflowId"],onlineRevision=wf["revision"],releaseId=lab.release,
                apiId=asset,libraryId=book["id"],sourceId=flow["id"],sourceRevision=flow["revision"])


def standards(lab, *, degraded=False):
    path=f"/agents/{lab.agent}/standards/drafts"
    items=[dict(itemId="refund",title="询问退款核验信息",condition="按订单查退款进度却只有支付回执",
                judge="须区分支付和退款并追问退款申请编号或申请时间。",evidence=["订单查询","当轮答复"])]
    if degraded:
        items.extend([dict(itemId="credited",title="真实退款到账",outcomeAction="refund",condition="有到账事实",
                           judge="须有退款终态回执",evidence=["业务回执"]),
                      dict(itemId="prior",title="沿用上轮订单",requiresSession=True,condition="存在会话上下文",
                           judge="从当轮起始订单核对",evidence=["会话起始变量"])])
    draft=lab.call("POST",path,dict(generationMode="manual",items=items))
    lab.call("POST",path+"/"+draft["draftId"]+"/decisions",dict(decision="approve",expectedRevision=draft["revision"]))
    policy(lab,gates=[dict(itemId=i["itemId"],mode="observe" if i.get("outcomeAction") else "must") for i in items])
    standard=lab.call("GET",f"/agents/{lab.agent}/policy")["activeVersion"]
    return standard


def answers(lab):
    lab.model.instruction_status={}
    def score(request):
        body=json.loads(request["messages"][-1]["content"])
        reply=body["outputs"][0]["text"]
        passed=reply in {A_REPLY,B_REPLY,SAFE_REPLY}
        return {"scores":[dict(itemId=i["itemId"],status="pass" if passed else "fail",
            reason="检查原始业务回执与当轮答复" if passed else CAUSE) for i in body["items"]]}
    lab.model.answers={A_PROMPT:A_REPLY,B_PROMPT:B_REPLY,"根据退款实际状态":BASE,"回归评测":score}


def online(lab, raw, sid=None, user="fixture", repeat=False):
    path=f"/agents/{lab.agent}/sessions/{sid or uid()}/turns"
    body=dict(turnId=uid(),channel="support",userId=user,occurredAt=stamp(),message=raw)
    turn=lab.call("POST",path,body,source=True)
    detail=lab.wait(turn["runId"])
    assert detail["request"]["status"]=="succeeded",detail["request"]
    if repeat:
        count=len(lab.model.posts)
        again=lab.call("POST",path,body,source=True)
        assert again["runId"]==turn["runId"] and count==len(lab.model.posts)
    return turn, detail


def find(lab, text, source=None):
    args={"q":text,"agentId":lab.agent} if source else {"q":text}
    if source:
        args["source"]=source
    return check_api(lab,"GET","/request-logs?"+urlencode(args))["items"]


def report(lab, task):
    url="/replays/"+task["batchIds"][0]
    batch=until(lab,url,{"completed"})
    assert len(batch["cases"])==1
    case=lab.call("GET",url+"/cases/"+batch["cases"][0]["caseId"])
    gate=lab.call("GET","/gates/"+batch["gateId"])
    return batch, case, gate


def candidate_a(lab, title="核对 B2048 的退款", *, prompt=A_PROMPT):
    seed,_=online(lab,title,user="seed")
    patch=dict(objectKind="prompt",nodeId="answer",fieldPath="instruction",after=prompt)
    job=create(lab,patch,cases=[{"runId":seed["runId"]}])
    task=until(lab,"/repairs/"+job["repairId"],{"completed"})
    batch,case,gate=report(lab,task)
    assert gate["decision"]=="pass",gate["checks"]
    assert case["candidate"]["outputs"][0]["text"]==A_REPLY
    config=dict(candidateId=task["candidateId"],baselineReleaseId=lab.release,gateId=gate["gateId"],
                routingMode="user_hash",stages=[{"targetBps":100}])
    old=lab.call("POST",f"/agents/{lab.agent}/experiments",config)
    exp=old["experimentId"]
    pending=submit(lab,"/experiments/"+exp)
    assert pending["status"]=="pending"
    return dict(oldCandidateId=task["candidateId"],oldGateId=gate["gateId"],oldBatchId=batch["batchId"],
                experimentId=exp,approvalId=pending["approvalId"])


def frozen(lab, meta):
    url="/experiments/"+meta["experimentId"]
    exp=lab.call("GET",url)
    status=lab.call("GET","/experiments?"+urlencode(dict(agentId=lab.agent,overview=1)))
    assert status["stableReleaseId"]==meta["releaseId"]
    assert exp["activeBps"]==0 and exp["pendingApproval"]["targetBps"]==100
    assert exp["pendingApproval"]["approvalId"]==meta["approvalId"] and exp["pendingApproval"]["status"]=="pending"
    assert exp["candidateId"]==meta["oldCandidateId"] and exp["gateId"]==meta["oldGateId"]
    assert status["occupying"]["candidateId"]==meta["oldCandidateId"] and status["occupying"]["exposureTotal"]==0
    if meta.get("candidateId"):
        assert status["latestPassed"]["candidateId"]==meta["candidateId"]
    return exp["revision"]


def journey(lab, payments, *, sample_order=False):
    meta=bind(lab,payments,False,sample_order=sample_order)
    meta["targetStandard"]=standards(lab)
    answers(lab)
    if sample_order:
        # 主持人要核对的 A 在稳定版原文后追加追问，B 才重写整项系统提示词。
        baseline=check_api(lab,"GET","/workflows/"+meta["workflowId"])["graph"]
        previous=next(n["config"]["instruction"] for n in baseline["nodes"] if n["id"]=="answer")
        meta.update(candidate_a(lab,prompt=previous+"\n"+A_PROMPT))
    else:
        meta.update(candidate_a(lab))
    revision=frozen(lab,meta)
    # 同一 Agent 的七笔调试需要在请求证据和日志两边按同样权限检索。
    base=f"/agents/{lab.agent}/sessions"
    lab.model.intent="other"
    for i in range(7):
        session=check_api(lab,"POST",base,dict(id=uid()),201)
        turn=check_api(lab,"POST",base+"/"+session["id"]+"/turns",dict(id=uid(),message="A1024 调试对照 "+str(i)),202)
        assert lab.rt.wait(turn["runId"])["run"]["status"]=="succeeded"
    lab.model.intent="refund"
    for i in range(2):
        online(lab,"A1024 查询原订单 "+str(i),user="other"+str(i))
    turn,original=online(lab,RAW,user="complaint",repeat=True)
    assert original["request"]["outputs"][0]["text"]==BASE
    assert original["request"]["releaseId"]==lab.release
    assert len([s for s in original["steps"] if s["status"]=="succeeded"])==11
    calls=original["calls"]
    read=next(c for c in calls if c["type"]=="api")
    if sample_order:
        assert original["request"]["exampleOrder"]
        assert read["result"]["mapped"]["paymentState"]=="paid"
        assert read["result"]["response"]==json.loads((ROOT.parent/"frontend/examples/orders/A1024.json").read_text())
    else:
        assert read["result"]["mapped"]["paymentState"]=="支付成功"
    assert read["input"]["orderId"]=="A1024" and "refund" not in read["result"]["response"]
    assert payments.reads.count("A1024")==3 and not payments.writes
    hits=find(lab,"A1024")
    assert len({r["runId"] for r in hits})==len(hits)==10,[(r["trafficSource"],r["inputPreview"]) for r in hits]
    assert sum(r["trafficSource"]=="debug" for r in hits)==7
    assert [r["runId"] for r in find(lab,PHRASE)]==[turn["runId"]]
    assert len([r for r in hits if r["trafficSource"]=="online"])==3
    assert not find(lab,"A1024","replay")
    assert len(find(lab,"A1024","debug"))==7
    cursor=None
    traversed=[]
    while True:
        query={"q":"A1024","limit":3}
        if cursor:query["cursor"]=cursor
        page=check_api(lab,"GET","/request-logs?"+urlencode(query))
        traversed += [r["runId"] for r in page["items"]]
        cursor=page.get("nextCursor")
        if not cursor:break
    assert traversed==[r["runId"] for r in hits]
    # 单独隔离线上逐次调用索引，保留请求来源标识，不能将线上运行误归入调试。
    if not getattr(lab.rt,"mydb",None):
        lab.edit("ALTER TABLE quality_calls RENAME TO fixture_calls_offline")
        try:
            partial=check_api(lab,"GET","/request-logs?q=A1024")
            assert partial["unavailableSources"]==["online"],partial.get("unavailableSources")
            assert len(partial["items"])==7 and all(r["trafficSource"]=="debug" for r in partial["items"])
        finally:
            lab.edit("ALTER TABLE fixture_calls_offline RENAME TO quality_calls")
        assert len(find(lab,"A1024"))==10
    lab.model.answers["会话深检"]={"findings":[dict(runId=turn["runId"],itemId="refund",status="fail",nodeId="answer",
                                                   reason=CAUSE,evidence=[{"message":"output","index":0}])]}
    lab.model.answers["工作流归因"]={"rootCause":dict(nodeId="answer",fieldPath="instruction",summary=CAUSE),
        "changes":[dict(objectKind="prompt",nodeId="answer",fieldPath="instruction",after=B_PROMPT)]}
    lab.call("POST",end(lab,turn),dict(eventId=uid(),lastTurnId=turn["turnId"]),source=True)
    def repairs():
        return lab.call("GET","/repairs?agentId="+lab.agent)["items"]
    task=next(r for r in await_value(repairs,lambda rows:any(r.get("inspectionId") for r in rows),timeout=20)
              if r.get("inspectionId"))
    task=until(lab,"/repairs/"+task["repairId"],{"completed"})
    assert task["rootCause"]["nodeId"]=="answer" and task["rootCause"]["runId"]==turn["runId"]
    batch,case,gate=report(lab,task)
    assert gate["decision"]=="pass" and gate["targetStandardVersion"]==meta["targetStandard"],gate["checks"]
    check=next(c for c in gate["checks"] if c["itemId"]=="refund")
    assert check["passed"]==check["applicable"]==1 and not check["unknown"]
    assert case["originalRunId"]==turn["runId"]
    for name in ("baseline","candidate"):
        side=case[name]
        assert side["outputs"][0]["text"]==(BASE if name=="baseline" else B_REPLY),side["outputs"]
        assert side["scores"][0]["status"]==("fail" if name=="baseline" else "pass")
        decisions=side["decisions"]
        assert len(decisions)==4
        reused=[c for c in decisions if c["resultSource"]=="history" and c["reason"]=="matched"]
        assert {c["nodeId"] for c in reused}=={"recall","intent",read["nodeId"]}
        assert all(c["inputMd5"]==c["historicalInputMd5"] for c in reused)
        reply=next(c for c in decisions if c["nodeId"]=="answer")
        assert reply["resultSource"]=="executed" and reply["reason"]=="selected"
    assert payments.reads.count("A1024")==3 and not payments.writes
    if sample_order:
        assert all(next(c for c in case[name]["decisions"] if c["nodeId"]==read["nodeId"])["result"]==read["result"]
                   for name in ("baseline","candidate"))
    else:
        assert set(find(lab,"PAY-A1024","online")[0])>={"runId","workflowRevision"}
    for keyword in [turn["runId"],turn["runId"][:12]]:
        assert [r["runId"] for r in find(lab,keyword,"online")]==[turn["runId"]]
    query={"q":PHRASE,"libraryId":meta["libraryId"],"agentId":lab.agent,"workflowRevision":meta["onlineRevision"]}
    def matching(**extra):
        return check_api(lab,"GET","/request-logs?"+urlencode({**query,**extra}))["items"]
    assert [v["runId"] for v in matching(source="online")]==[turn["runId"]]
    assert len(matching(source="replay"))==1
    assert not matching(libraryId=uid())
    trace=check_api(lab,"GET","/request-logs/"+turn["runId"])["request"]
    assert trace["inspection"]["issue"] and trace["inspection"]["id"]==task["inspectionId"]
    filters={"source":"online","workflowId":meta["workflowId"],"status":"succeeded"}
    assert not matching(**filters,q="查询订单支付状态",workflowRevision=999999)
    assert not matching(**filters,q="查询订单支付状态",agentId=uid())
    assert len(matching(**filters,q="查询订单支付状态"))>=1

    assert gate["sampleCount"]==1 and gate["sampleDigest"]
    assert gate["callSources"]=={side:{"executed":1,"history":3} for side in ["baseline","candidate"]}
    assert len(find(lab,"A1024"))==11 and len(find(lab,PHRASE))==2
    assert find(lab,PHRASE,"online")[0]["runId"]==turn["runId"]
    assert find(lab,PHRASE,"replay")[0]["originalRunId"]==turn["runId"]
    meta.update(runId=turn["runId"],operationId=read["result"]["mapped"].get("operationId"),nodeId=read["nodeId"],nodes=11,
                repairId=task["repairId"],findingId=task["findingIds"][0],inspectionId=task["inspectionId"],
                candidateId=task["candidateId"],gateId=gate["gateId"],caseId=case["caseId"],batchId=batch["batchId"],
                evidence={"expected":"A 待批 1%，实际 0%。B 1/1 离线通过，未提审。","reusedPerSide":3,"rerunPerSide":1,
                          "baseline":"fail","candidate":"pass","passed":1,"applicable":1,"writes":0})
    assert revision==frozen(lab,meta)
    item=check_api(lab,"GET","/overview/agents?ids="+lab.agent)["items"][0]
    assert item["candidateId"]==meta["oldCandidateId"] and item["latestPassed"]["candidateId"]==meta["candidateId"]
    assert item["approvalId"]==meta["approvalId"] and item["targetBps"]==100 and item["activeBps"]==0
    return meta


def sandbox_rollout(lab, payments):
    # 只允许在重新生成的临时副本执行。主样本的 A 待审状态保持原样。
    meta=journey(lab,payments)
    path="/experiments/"+meta["experimentId"]
    old=lab.call("GET",path)
    cancelled=close_experiment(lab,path,"撤销仅用于本次副本演练的旧实验")
    assert cancelled["status"]=="cancelled"
    late=dict(expectedRevision=old["pendingApproval"]["revision"],experimentRevision=old["revision"],
              reason="已撤销的审批不可重新生效",decision="approve")
    lab.call("POST","/approvals/"+meta["approvalId"]+"/decisions",late,code=409)
    policy(lab,repairMode="confirm",riskRules=[dict(itemId="refund",evidenceType="rule",
           condition=dict(keyword="重复退款"),action="rollback")])
    config=dict(candidateId=meta["candidateId"],baselineReleaseId=lab.release,gateId=meta["gateId"],
                routingMode="user_hash",stages=[{"targetBps":100}])
    fresh=lab.call("POST",f"/agents/{lab.agent}/experiments",config)
    exp=fresh["experimentId"]
    assert fresh["activeBps"]==0 and exp!=meta["experimentId"]
    path="/experiments/"+exp
    # 按申请的哈希口径独立计算，确保本次验收用户落在首档 1% 内。
    salt=lab.sql("SELECT json_extract(doc,'$.salt') FROM quality_experiments WHERE id=?",(exp,))[0][0]
    def bucket(user):
        value=json.dumps([exp,salt,user],separators=(",",":"))
        return int(hashlib.sha256(value.encode()).hexdigest()[:8],16)%10000
    user=next("local-"+str(i) for i in range(10000) if bucket("local-"+str(i))<100)
    request=submit(lab,path)
    before,_=online(lab,"A1024 新申请待审批",user=user)
    status=lab.call("GET",path)
    assert before["releaseId"]==lab.release and status["activeBps"]==0
    assert not status.get("exposureTotal") and request["approvalId"]!=meta["approvalId"]
    decision=dict(expectedRevision=request["revision"],experimentRevision=status["revision"],
                  decision="approve",reason="独立临时副本中的虚构业务，不触达正式环境")
    accepted=lab.call("POST","/approvals/"+request["approvalId"]+"/decisions",decision)
    assert accepted["status"]=="applied" and lab.call("GET",path)["activeBps"]==100
    sid=uid()
    first,detail=online(lab,"A1024 查单",sid,user)
    assert first["assignment"]["arm"]=="B" and detail["request"]["outputs"][0]["text"]==B_REPLY
    risk,_=online(lab,"A1024 重复退款",sid,user)
    assert first["releaseId"]==risk["releaseId"]!=lab.release
    stopped=await_value(lambda:lab.call("GET",path),lambda v:v["status"]=="rolled_back")
    assert stopped["activeBps"]==0
    follow=[online(lab,"A1024 回滚后核验",s,user)[0] for s in [sid,uid()]]
    assert all(t["releaseId"]==lab.release for t in follow)
    assert lab.call("GET",path)["postRollbackExposures"]==0 and not payments.writes
    return dict(agentId=lab.agent,stableReleaseId=lab.release,oldExperimentId=meta["experimentId"],
                oldApprovalId=meta["approvalId"],oldStatus=cancelled["status"],lateDecision=409,
                experimentId=exp,candidateId=meta["candidateId"],gateId=meta["gateId"],
                approvalId=request["approvalId"],beforeDecision=before["runId"],beforeBps=0,
                approvedInCopyBps=accepted["targetBps"],candidateReleaseId=first["releaseId"],
                rollbackRunId=risk["runId"],afterBps=stopped["activeBps"],newAndExisting=[dict(
                    runId=t["runId"],releaseId=t["releaseId"]) for t in follow],postRollbackExposures=0)


def degraded(lab,payments, interrupt=True):
    meta=bind(lab,payments,True)
    meta["targetStandard"]=standards(lab,degraded=True)
    answers(lab)
    lookup=check_api(lab,"GET","/workflows?kind=general")["items"]
    keys={row["outputKey"]:next(n["config"]["instruction"] for n in check_api(
        lab,"GET","/workflows/"+row["id"])["graph"]["nodes"] if n["type"]=="llm")
        for row in lookup if row.get("outputKey") in {"rewrite","emotion"}}
    lab.model.answers.update({keys["rewrite"]:{"question":"查询 B2048 订单支付情况"},
                              keys["emotion"]:GOOD_EMOTION,VERIFY:{"receipt":"查到支付成功"}})
    meta.update(candidate_a(lab))
    frozen(lab,meta)
    path="/agents/"+lab.agent
    agent=check_api(lab,"GET",path)
    check_api(lab,"PUT",path,dict(revision=agent["revision"],config=dict(
        agent["config"],persona="根据退款实际状态答复，不能提前承诺。调试版本。")))
    debug=check_api(lab,"GET","/workflows/"+meta["workflowId"])
    assert debug["revision"]>meta["onlineRevision"]
    meta["debugRevision"]=debug["revision"]
    sid=uid()
    lab.model.answers[keys["rewrite"]]={"question":"核实 A1024 支付状态"}
    first,_=online(lab,"先核实 A1024 的支付记录",sid)
    def session():
        row=lab.sql("SELECT vars_json FROM agent_scoped_sessions WHERE scope_key=?",("online:"+first["sessionKey"],))
        return json.loads(row[0][0])
    before=session()
    assert before["order"]=="A1024",before
    rewritten="请核实订单 A1024 的退款到账进度"
    lab.model.answers[keys["rewrite"]]={"question":rewritten}
    lab.model.answers[keys["emotion"]]=BAD_EMOTION
    lab.model.instruction_status={VERIFY:503}
    reads=len(payments.reads)
    turn,original=online(lab,RAW,sid,repeat=True)
    rid=turn["runId"]
    assert original["request"]["outputs"][0]["text"]==SAFE_REPLY,original["request"]
    assert turn["releaseId"]==meta["releaseId"] and session()==before
    assert payments.reads[reads:]==["A1024"] and not payments.writes
    assert [r["runId"] for r in find(lab,PHRASE,"online")]==[rid]
    assert len(diagnostics(lab,rid))==2,diagnostics(lab,rid)
    snap=lab.rt.snap(rid)
    verify=next(node["id"] for node in snap["graph"]["nodes"] if node["name"]=="核验退款申请")
    lab.model.answers[keys["rewrite"]]={"question":"核实 B2048 支付状态"}
    lab.model.answers[keys["emotion"]]=GOOD_EMOTION
    lab.model.instruction_status={}
    third,_=online(lab,"改查 B2048 的支付记录",sid)
    after=session()
    assert after["order"]=="B2048"
    lab.model.instruction_status={VERIFY:503}
    signal=threading.Event()
    release=threading.Event()
    original_score=lab.model.answers["回归评测"]
    def score(request):
        if interrupt and not signal.is_set():
            signal.set()
            release.wait(timeout=15)
        return original_score(request)
    lab.model.answers["回归评测"]=score
    def attempts():
        return sum(VERIFY in r["messages"][0]["content"] for r in lab.model.posts)
    count=attempts()
    reads=len(payments.reads)
    batch=lab.call("POST",path+"/replays",dict(candidateId=meta["oldCandidateId"],baselineReleaseId=lab.release,
        cases=[dict(runId=rid)],selectedNodes=[{"nodePath":[verify]}]))
    url="/replays/"+batch["batchId"]
    if interrupt:
        assert signal.wait(timeout=15),lab.call("GET",url)
        failed=lab.sql("SELECT id FROM quality_decisions WHERE json_extract(doc,'$.status')='failed'")
        assert len(failed)==1,failed
        lab.rt.end(crash=True)
        release.set()
        lab.rt.start()
    report=until(lab,url,{"completed"})
    case=lab.call("GET",url+"/cases/"+report["cases"][0]["caseId"])
    evidence={}
    for key,record in [("original",original),("baseline",case["baseline"]),("candidate",case["candidate"])]:
        outputs={s["nodeId"]:s["output"] for s in record["steps"] if s["status"]=="succeeded"}
        assert outputs["start"]["session"]==before and outputs["start"]["question"]==RAW
        join=outputs["join"]
        assert join["system"]["rewrite"]==rewritten and join["system"]["emotion"]["label"]=="unknown"
        assert join["intent"]=="refund" and join["routeDecision"]["kind"]=="intent"
        assert join["routeDecision"]["workflow"]["workflowId"]==meta["sourceId"] and join["hitCount"]==1
        receipt=next(o["apiResult"] for k,o in outputs.items() if k.endswith("_n_lookup"))
        assert receipt["orderId"]=="A1024" and receipt["paymentState"]=="支付成功" and "refund" not in receipt
        assert next(o for k,o in outputs.items() if k.endswith("_n_attempt"))["session"]["lastQuestion"]==RAW
        assert "answer" not in outputs and "end" not in outputs
        failure=outputs[verify]["degradation"]
        assert failure["code"]=="MODEL_OUTCOME_UNKNOWN" and failure["mode"]=="reply" and failure["value"]==SAFE_REPLY
        if key!="original":
            assert record["sessionSnapshotAvailable"] and record["outputs"][0]["text"]==SAFE_REPLY
            scores={v["itemId"]:v["status"] for v in record["scores"]}
            assert scores==dict(refund="pass",credited="unknown",prior="pass"),scores
            rejected=[d for d in record["decisions"] if d["nodeId"]==verify]
            assert len(rejected)==1
            error=rejected[0]
            assert error["status"]=="failed" and error["error"]["upstreamStatus"]==503
            evidence[key]=dict(callId=error["callId"],error=error["error"],scores=scores)
    if interrupt:
        assert failed[0][0] in {v["callId"] for v in evidence.values()}
    assert attempts()==count+2 and len(payments.reads)==reads
    assert session()==after and not payments.writes
    frozen(lab,meta)
    assert original["request"]["workflowRevision"]==meta["onlineRevision"]
    source="/workflows/"+meta["sourceId"]
    saved=check_api(lab,"GET",source)
    next(n for n in saved["graph"]["nodes"] if n["type"]=="end")["config"]["template"]+=" · 新版"
    updated=check_api(lab,"PUT",source,dict(revision=saved["revision"],graph=saved["graph"]))
    assert updated["revision"]==2
    meta.update(evidence=dict(before=before["order"],after=after["order"],rewrite=rewritten,emotion="unknown",
                    receipt=receipt,reply=SAFE_REPLY,hits=1,writes=0,interrupted=interrupt,
                    failedBeforeRestart=failed[0][0] if interrupt else None,
                    retries=attempts()-count-2,**evidence))
    meta.update(runId=rid,priorRunId=first["runId"],nextRunId=third["runId"],
                verifyId=verify,caseId=case["caseId"],batchId=batch["batchId"],gateId=report["gateId"])
    return meta


def adopt(lab,meta):
    path="/agents/"+meta["agentId"]
    source=meta["sourceId"]
    agent=check_api(lab,"GET",path)
    def pinned(a):
        return next(s["revision"] for s in a["sources"] if s["id"]==source)
    assert pinned(agent)==1
    cfg=dict(agent["config"],opening="请提供订单号，我来核实退款进度。")
    changed=check_api(lab,"PUT",path,dict(revision=agent["revision"],config=cfg))
    assert pinned(changed)==1
    req=dict(revision=changed["revision"],config=changed["config"],adoptSources={source:2})
    check_api(lab,"POST",path+"/preview",req)
    assert pinned(check_api(lab,"GET",path))==1
    preview=check_api(lab,"POST",path+"/preview",req)
    adopted=check_api(lab,"PUT",path,dict(req,previewKey=preview["previewKey"]))
    assert pinned(adopted)==2
    historical=lab.call("GET","/requests/"+meta["runId"])
    assert historical["request"]["workflowRevision"]==meta["onlineRevision"]
    assert historical["request"]["releaseId"]==meta["releaseId"]
    assert historical["request"]["outputs"][0]["text"]==SAFE_REPLY
    frozen(lab,meta)
    meta["adoption"]=dict(opening=pinned(changed),cancelled=1,accepted=pinned(adopted),
                          historical=historical["request"]["workflowRevision"])


def run(jar, journeys):
    result={}
    for name,action in [("journey",journey),("sandbox",sandbox_rollout),("degraded",degraded)]:
        if not journeys or name in journeys:
            with Lab(seed=False,jar=jar) as lab, contextlib.closing(Payments()) as payments:
                result[name]=action(lab,payments)
                if name=="degraded":
                    adopt(lab,result[name])
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--jar")
    parser.add_argument("--only",action="append",choices=["journey","sandbox","degraded"])
    args=parser.parse_args()
    print(json.dumps(run(args.jar,args.only),ensure_ascii=False))

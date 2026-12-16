"""完整版本链路。Java + 独立数据库 + 本机替身，绝不调用真实模型、业务写入或正式分流。"""
import argparse
from contextlib import nullcontext
import json
from urllib.parse import urlencode
from mysql_support import temporary_mysql, dbsql
from quality_support import Lab, uid
from quality_us2 import policy, publish, end
from quality_us4 import create, until
from quality_us7 import approve, effect, upstream
from quality_review_knowledge import library, asset, edit, impact, published
from phase1_draft import envelope
from runtime_support import FIXTURE_KEY


def ap(lab):
    return "/agents/"+lab.agent


def versions(lab, **kwargs):
    route=ap(lab)+"/versions"
    data=lab.call("GET", route+("?"+urlencode(kwargs) if kwargs else ""))
    assert data["agentId"]==lab.agent
    rendered=json.dumps(data,ensure_ascii=False)
    assert FIXTURE_KEY not in rendered and lab.key not in rendered and lab.model.url not in rendered
    return data


def draft(lab):
    return lab.call("GET",ap(lab)+"/draft-preview")


def set_agent(lab, **changes):
    current=asset(lab,"GET",ap(lab))
    return asset(lab,"PUT",ap(lab),dict(revision=current["revision"],config=dict(current["config"],**changes)))


def replay(lab, candidate, run_id):
    new=lab.call("POST",ap(lab)+"/replays",dict(candidateId=candidate["candidateId"],
                  baselineReleaseId=lab.release,cases=[dict(runId=run_id)],selectedNodes=[]))
    batch=until(lab,"/replays/"+new["batchId"],{"completed"})
    result=lab.call("GET","/gates/"+batch["gateId"])
    assert batch["candidateId"]==candidate["candidateId"] and batch["releaseId"]==candidate["releaseId"]
    assert result["decision"]=="pass" and not result["stale"],result.get("reason")
    for key in ("baselineManifestDigest","candidateManifestDigest","targetStandardDigest","gatePolicyDigest"):
        assert result[key]==batch[key] and result[key]
    assert result["candidateManifestDigest"]==candidate["manifestDigest"]
    assert all(x["covered"] for x in result["changeCoverage"])
    assert "answer" in {v["nodePath"][0] for v in batch["selectedNodes"]}
    return batch,result


def experiment(lab, candidate, gate, code=201, gradual=True):
    steps=[dict(targetBps=100,metrics=[dict(metricId="successRate",absoluteLimit=95)])] if gradual else []
    return lab.call("POST",ap(lab)+"/experiments",dict(candidateId=candidate["candidateId"],
            baselineReleaseId=lab.release,gateId=gate["gateId"],reportDigest=gate["reportDigest"],
            routingMode="upstream" if gradual else "user_hash",stages=[*steps,dict(targetBps=10000)]),code)


def ask(lab, expect, **opts):
    turn=lab.turn("退款",**opts)
    result=lab.wait(turn["runId"])
    assert result["request"]["status"]=="succeeded"
    assert result["request"]["outputs"][0]["text"]==expect
    return result


def fixture(lab):
    lib,kb,chunk=library(lab,"共享政策","政策原文一")
    other=lab.agent=lab.new_agent(dict(name="共享政策使用者",libraries=[lib]))
    other_id=lab.register(other)
    publish(lab)
    lab.agent=lab.new_agent(dict(name="售后客服",persona="按原版规则负责查单",opening="您好，本次查哪笔订单？",libraries=[lib]))
    baseline=draft(lab)
    assert baseline["stableReleaseId"] is None and not versions(lab)["items"]
    lab.release=lab.register(lab.agent)
    publish(lab)
    policy(lab,repairMode="auto",gates=[dict(itemId="refund",mode="must")],
           inspection=dict(sampleBps=10000,idleSec=900,riskKeywords=[]))
    lab.model.answers.update({"按原版规则":"答复 A","按新版规则":"答复 B","后续编辑":"答复 C",
            "回归评测":dict(scores=[dict(itemId="refund",status="pass",reason="合成评测满足")]),
            "会话深检":dict(findings=[])})
    old=ask(lab,"答复 A")["request"]["runId"]
    set_agent(lab,persona="按新版规则核对付款与退款",opening="请提供退款申请时间。")
    preview=draft(lab)
    assert preview["stableReleaseId"]==lab.release and preview["allowedActions"]["edit"]
    change=next(x for x in preview["comparison"]["items"] if x["fieldPath"]=="persona")
    assert "原版" in change["before"] and "新版" in change["after"]
    body=dict(envelope(preview),baseReleaseId=lab.release,reason="验证新版指令")
    created=lab.call("POST",ap(lab)+"/draft-candidates",body,201)
    assert created["releaseId"]!=lab.release and created["sourceKind"]=="draft"
    set_agent(lab,persona="后续编辑，尚未回归")
    lab.call("POST",ap(lab)+"/draft-candidates",body,409)
    assert versions(lab)["stableReleaseId"]==lab.release
    return lib,kb,chunk,other,other_id,old,created


def lifecycle(lab):
    lib,kb,chunk,other,other_id,old,candidate=fixture(lab)
    origin=lab.release
    released=candidate["releaseId"]
    assert "后续编辑" not in json.dumps(versions(lab,releaseId=released),ensure_ascii=False)
    assert ask(lab,"答复 A")["request"]["releaseId"]==origin
    batch,gate=replay(lab,candidate,old)
    before=versions(lab,releaseId=released)
    assert before["batches"][0]["gate"]["eligible"] and before["batches"][0]["gate"]["gateId"]==gate["gateId"]
    assert not before["restore"]["allowed"]
    experiment(lab,candidate,dict(gate,reportDigest="不匹配"),409)
    exp=experiment(lab,candidate,gate)["experimentId"]
    approval=approve(lab,exp)
    holder=versions(lab)["occupying"]
    assert holder["activeBps"]==0 and holder["pendingApproval"]["status"]=="approved"
    effect(lab,exp,approval,1)
    assert versions(lab)["occupying"]["activeBps"]==100
    turns=[]
    for group,reply,key in [("A","答复 A",origin),("B","答复 B",released)]:
        turn=ask(lab,reply,userId=uid(),**upstream(exp,group))["request"]
        assert turn["releaseId"]==key
        turns.append(turn)
    # 两次工作流都成功仍不足以放量，须等两侧会话结束，且必过项都能回查答复。
    current=lab.call("GET","/experiments/"+exp)
    error=lab.call("POST","/experiments/"+exp+"/approvals",dict(stageId=current["nextStageId"],
             fromBps=100,targetBps=10000,expectedRevision=current["revision"],reportDigest=current["reportDigest"]),409)
    assert error["error"]["code"]=="GATE_BLOCKED"
    for turn in turns:
        lab.model.answers["会话深检"]=dict(findings=[],scores=[dict(runId=turn["runId"],itemId="refund",
                status="pass",evidence=[dict(message="output",index=0)])])
        receipt=lab.call("POST",end(lab,turn),dict(eventId=uid(),lastTurnId=turn["turnId"]),source=True)
        inspection=until(lab,"/inspections/"+receipt["inspectionId"],{"completed"})
        assert inspection["deepCount"]==1 and not inspection["findings"]
    step=approve(lab,exp)
    waiting=versions(lab,releaseId=released)
    assert waiting["stableReleaseId"]==origin and waiting["occupying"]["activeBps"]==100
    assert waiting["occupying"]["pendingApproval"]["targetBps"]==10000
    assert all(a["reportVerified"] for a in waiting["experiments"][0]["approvals"])
    effect(lab,exp,step,2)
    lab.release=released
    ready=versions(lab,releaseId=origin)
    assert ready["stableReleaseId"]==released and ready["previousStableReleaseId"]==origin
    assert ready["restore"]["allowed"],ready["restore"]
    restore=ap(lab)+"/versions/"+origin+"/restore-candidates"
    old_data=dict(baseReleaseId=released,dependencyDigest=ready["restore"]["dependencyDigest"],reason="恢复已核实的上一个版本")
    lab.call("POST",ap(lab)+"/versions/"+other_id+"/restore-candidates",old_data,404)
    lab.call("POST",ap(lab)+"/versions/"+released+"/restore-candidates",old_data,409)
    lab.call("POST",restore,dict(old_data,reason=" ",dependencyDigest="bad"),400)
    assert ask(lab,"答复 B")["request"]["releaseId"]==released
    # 共享知识统一走真实影响回归。旧恢复预览必须失效，当前草稿和其他 Agent 的内容都不能被回滚。
    _,path,report=impact(lab,create(lab,edit(lib,chunk,"共享政策二")))
    assert report["canPublish"] and {r["releaseId"] for r in report["references"]}=={origin,released,other_id}
    published(lab,path,report)
    lab.call("POST",restore,old_data,409)
    updated=versions(lab,releaseId=origin)["restore"]
    assert updated["allowed"] and updated["dependencyDigest"]!=old_data["dependencyDigest"]
    body=dict(old_data,dependencyDigest=updated["dependencyDigest"])
    key=uid()
    restored=lab.call("POST",restore,body,201,key)
    assert lab.call("POST",restore,body,201,key)==lab.call("POST",restore,body,201)==restored
    assert restored["sourceKind"]=="restore" and restored["restoreFromReleaseId"]==origin
    assert restored["releaseId"] not in (origin,released)
    assert lab.call("GET",ap(lab)+"/releases")["stableReleaseId"]==released
    assert asset(lab,"GET",ap(lab))["config"]["persona"].startswith("后续编辑")
    options=lab.call("GET","/repairs?selection=1&agentId="+lab.agent)["items"]
    assert any(x["candidateId"]==restored["candidateId"] and x["sourceKind"]=="restore" for x in options)
    trial=ask(lab,"答复 B")["request"]["runId"]
    # 历史批准及历史准入不能授权新的恢复候选。
    experiment(lab,restored,gate,409,False)
    new_batch,new_gate=replay(lab,restored,trial)
    assert new_gate["reportDigest"]!=gate["reportDigest"]
    history=versions(lab,releaseId=restored["releaseId"],compareTo="stable")
    assert history["version"]["restoreFromReleaseId"]==origin
    assert history["comparison"]["baseReleaseId"]==released
    assert versions(lab,sourceKind="restore")["items"][0]["releaseId"]==restored["releaseId"]
    exp2=experiment(lab,restored,new_gate,gradual=False)["experimentId"]
    assert versions(lab)["occupying"]["activeBps"]==0
    assert approve(lab,exp2)["status"]=="applied"
    lab.rt.end()
    lab.rt.start()
    again=versions(lab)
    assert again["stableReleaseId"]==restored["releaseId"] and again["previousStableReleaseId"]==released
    assert ask(lab,"答复 A")["request"]["releaseId"]==restored["releaseId"]
    assert asset(lab,"GET",ap(lab))["config"]["persona"].startswith("后续编辑")
    assert asset(lab,"GET",kb)["chunks"][0]["answer"]=="共享政策二"
    for agent in [other,lab.agent]:
        evidence=lab.wait(lab.turn("退款",agentId=agent)["runId"])
        assert any(h["text"]=="共享政策二" for call in evidence["calls"] if call["type"]=="knowledge"
                   for h in call["result"]["hits"])
    assert not lab.model.writes
    print("草稿 A → 冻结 B → 后续草稿 C → 1% 首档 → 全量 B → 共享知识发布 → 独立恢复候选 → 回归审批及重启通过。")


def drift(lab,mysql):
    _,_,_,_,_,run_id,candidate=fixture(lab)
    _,gate=replay(lab,candidate,run_id)
    # 只在本进程创建的隔离库中模拟落库内容与快照摘要不一致。
    lab.rt.end()
    if mysql:
        assert lab.rt.mydb.startswith("qa_")
    sql="UPDATE quality_releases SET doc=json_set(doc,'$.config.persona','模拟漂移') WHERE id='"+candidate["releaseId"]+"'"
    if mysql:dbsql(sql,lab.rt.mydb)
    else:lab.edit(sql)
    lab.rt.start()
    assert lab.call("GET","/gates/"+gate["gateId"])["stale"]
    assert not versions(lab,releaseId=candidate["releaseId"])["batches"][0]["gate"]["eligible"]
    experiment(lab,candidate,gate,409)
    print("同一发布编号下配置与冻结清单不一致，版本详情、报告和实验创建均拒绝放行。")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--mysql",action="store_true")
    parser.add_argument("--case",choices=["lifecycle","drift"])
    args=parser.parse_args()
    with temporary_mysql() if args.mysql else nullcontext():
        if args.case!="drift":
            with Lab(seed=False) as temp:lifecycle(temp)
        if args.case!="lifecycle":
            with Lab(seed=False) as temp:drift(temp,args.mysql)

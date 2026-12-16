"""010 AC-041..045。测试库内用独立 cookie 会话验证权限及审批分离，不连接现网。"""
import json
import secrets
from quality_support import Lab,uid
from quality_us7 import create, approve
from quality_us2 import policy
from runtime_support import await_value


class Member:
    def __init__(self,rt,token=None):
        self.rt=rt
        self.cookie=""
        if token:
            self.principal=self.call("POST","/team/session",{"accessKey":token})["member"]

    def call(self,method,path,body=None,status=None,extra=None):
        headers={"Origin":self.rt.origin,"Content-Type":"application/json","Idempotency-Key":uid(),**(extra or {})}
        if self.cookie:headers["Cookie"]=self.cookie
        buf=json.dumps(body,ensure_ascii=False).encode() if body is not None else None
        code,meta,raw=self.rt.raw(method,path,buf,headers)
        answer=json.loads(raw) if raw else {}
        assert (code==status if status else 200<=code<300),(path,code,answer.get("error",{}).get("code"))
        if 'set-cookie' in meta:
            cookie=meta['set-cookie']
            assert 'HttpOnly' in cookie and 'SameSite=Strict' in cookie
            self.cookie=cookie.split(';')[0]
        return answer


def enable(rt):
    path=rt.dir/"team-bootstrap"
    secret=secrets.token_urlsafe(38)
    path.write_text(secret);path.chmod(0o600)
    rt.end()
    rt.extra_env['MODEL_UI_TEAM_BOOTSTRAP_FILE']=str(path)
    rt.start()
    return secret


def run():
    with Lab() as lab:
        a=lab.agent
        b=lab.new_agent({"name":"不可见对照"})
        f=lab.rt.api("GET","/agents/"+a)[1]["workflowId"]
        g=lab.rt.api("GET","/agents/"+b)[1]["workflowId"]
        exp,gate=create(lab,"user_hash")
        assert not Member(lab.rt).call('GET','/team/session')['team']
        boot=enable(lab.rt)
        anyone=Member(lab.rt)
        anyone.call('GET','/agents',status=401)
        anyone.call('GET','/operations',status=401)
        anyone.call('POST','/team/session',{"accessKey":"invalid"},401)
        owner=Member(lab.rt,boot)
        owner.call('GET','/agents/'+a,status=403)
        agentPath='/agents/'+a
        def add(name,actions):
            m=dict(name=name,actions=actions,resources={'agents':[a]},active=True)
            r=owner.call("POST","/team/members",m,201)
            return Member(lab.rt,r["accessKey"]),dict(m,id=r["id"],revision=r["revision"])
        both,both_row=add("编排兼审核",["view","edit","debug","apply","approve"])
        viewer,view_row=add("观察员",["view"])
        review,review_row=add("质检",["view","review"])
        approver,approve_row=add("放量审核",["view","approve"])
        standby,_=add("未授权",[])
        standby.call('GET',agentPath,status=403)
        assert {r["id"] for r in viewer.call('GET','/agents')['items']}=={a}
        assert {r["id"] for r in viewer.call('GET','/workflows')['items']}=={f}
        assert viewer.call('GET','/catalog/agents/items')['total']==1
        viewer.call('GET','/workflows/'+g,status=403)
        viewer.call('GET','/agents/'+b,status=403)
        viewer.call('GET','/quality/agents/'+b+'/releases',status=403)
        viewer.call('GET','/team/members',status=403)
        viewer.call('GET','/operations',status=403)
        assert not viewer.call("GET","/health")["capabilities"]["operations"]
        snapshot=owner.call("GET","/operations")
        assert owner.call("GET","/health")["capabilities"]["operations"]
        for queue in ('online','debug'):
            data=snapshot['capacity'][queue]
            assert "agents" not in data and "overdueRuns" not in data and not (data.get("lastRejected") or {}).get("agentId")
        assert lab.key not in json.dumps(snapshot) and a not in json.dumps(snapshot)
        viewer.call('GET','/team/objects?kind=agents',status=403)
        choices=owner.call('GET','/team/objects?kind=agents&q='+a)["items"]
        assert len(choices)==1 and set(choices[0])=={"id","name"} and choices[0]["id"]==a
        for kind in ("workflows","knowledge","functions","apis","models","mcp"):
            assert all(set(item)=={"id","name"} for item in owner.call("GET","/team/objects?kind="+kind)["items"])
        viewer.call('GET','/team/audit',status=403)
        viewer.call('POST',agentPath+'/sessions',{'id':uid()},403)
        viewer.call('PUT',agentPath,{},403)
        both.call('POST',agentPath+'/sessions',{'id':uid()},201)
        base='/quality/experiments/'+exp
        e=both.call('GET',base)
        active=next(s for s in e["stages"] if s["stageId"]==e["nextStageId"])
        cmd={"stageId":e["nextStageId"],"fromBps":0,"targetBps":active["targetBps"],"expectedRevision":e["revision"],"reportDigest":e["reportDigest"]}
        owner.call("POST",base+"/approvals",cmd,403)
        review.call("POST",base+"/approvals",cmd,403)
        proposal=both.call("POST",base+"/approvals",cmd,201)
        assert proposal["separateApproval"] and proposal["requestedBy"]==both_row["id"]
        key=proposal['approvalId'];url='/quality/approvals/'+key+'/decisions'
        decision={"decision":"approve","reason":"隔离验证","expectedRevision":proposal["revision"],
                 "experimentRevision":both.call("GET",base)["revision"]}
        both.call('POST',url,decision,403)
        viewer.call('POST',url,decision,403)
        owner.call('PUT','/team/policy',dict(revision=1,separate=False))
        both.call('POST',url,decision,403)
        reviewers="/team/approvals/"+key+"/reviewers"
        eligible=both.call('GET',reviewers)
        assert [r["id"] for r in eligible["items"]]==[approve_row["id"]]
        assert eligible["approvalId"]==key and eligible["revision"]==proposal["revision"] and not eligible["canDecide"]
        assert both.call("GET",base)["reviewers"]==eligible and eligible["canTransfer"]
        assert approver.call("GET",base)["reviewers"]["canDecide"]
        assert not viewer.call("GET",base)["canStop"] and not viewer.call("GET",base)["canApply"]
        path="/team/tasks/"+key
        task=dict(kind="approval",ownerId=approve_row["id"],note="交接同一份候选报告",revision=0,objectRevision=proposal["revision"])
        both.call("PUT",path,task)
        result=approver.call('GET',"/team/tasks")["items"][0]
        assert result["experimentId"]==exp
        assert result["evidence_id"]==proposal["reportId"] and result["object_revision"]==proposal["revision"]
        approver.call('PUT',path,task,409)
        approver.call('PUT',path,dict(task,ownerId=both_row['id'],revision=1))
        both.call('POST',url,decision,403)
        change="/team/members/"+approve_row["id"]
        owner.call('PUT',change,dict(approve_row,active=False))
        approver.call('POST',url,decision,401)
        assert both.call('GET',reviewers)["blocked"]
        assert both.call('GET',base)["activeBps"]==0
        reviewer,_=add("替代审核",["view","approve"])
        rejection=dict(decision,decision="reject")
        assert reviewer.call('POST',url,rejection)["status"]=="rejected"
        assert reviewer.call('POST',url,rejection)["decidedBy"]==reviewer.principal["id"]
        assert both.call('GET',base)["activeBps"]==0
        owner.call('PUT',change,approve_row,409)
        rows=owner.call('GET','/team/audit?objectId='+key)['items']
        assert any(r['action']=='handover' for r in rows) and any(r['result']==403 for r in rows)
        assert len([r for r in rows if r['action']=='reject' and r['member_id']==reviewer.principal['id']])==1
        assert any(r['action']=='receipt' for r in rows)
        assert any(r['result']==401 and r['member_id']==approve_row['id'] for r in rows)
        assert boot not in json.dumps(rows)
        withdraw,withdraw_row=add("撤销负责人",["view","withdraw"])
        stop,_=add("停流负责人",["view","stop"])
        close=dict(expectedRevision=both.call("GET",base)["revision"],reason="撤回本轮零流量候选")
        for denied in (both,review,stop):
            denied.call("POST",base+"/stop",close,403)
        stopped=withdraw.call("POST",base+"/stop",close)
        assert stopped["status"]=="cancelled" and stopped["activeBps"]==0
        audit=owner.call("GET","/team/audit?objectId="+exp+"&memberId="+withdraw_row["id"])["items"]
        assert len(audit)==1 and audit[0]["action"]=="withdraw" and audit[0]["reason"]==close["reason"]
        lab.rt.end()
        del lab.rt.extra_env['MODEL_UI_TEAM_BOOTSTRAP_FILE']
        lab.rt.start()
        anyone.call('GET','/agents',status=401)
        anyone.call('GET','/operations',status=401)
        assert Member(lab.rt,boot).call('GET','/team/audit?objectId='+key)['items']
        print("团队独立身份、范围与计数、授权撤销、职责分离、回退模式保护、交接并发、审计与重启通过。")
    for automatic in (False,True):
        risk_audit(automatic)


def risk_audit(automatic):
    with Lab() as lab:
        bps=10000 if automatic else 500
        exp,gate=create(lab,"user_hash",[{"targetBps":bps}])
        approve(lab,exp)
        policy(lab,repairMode="confirm",riskRules=[{"itemId":"refund","evidenceType":"rule",
              "condition":{"keyword":"已重复退款"},"action":"rollback"}])
        rt=lab.rt
        owner=Member(rt,enable(rt))
        def actor(name,action):
            record=owner.call("POST","/team/members",dict(name=name,active=True,
                actions=["view",action],resources={"agents":[lab.agent]}),201)
            return Member(rt,record["accessKey"])
        withdraw=actor("仅可撤销","withdraw")
        stop=actor("应急停流","stop")
        path="/quality/experiments/"+exp
        current=stop.call("GET",path)
        assert current["activeBps"]==bps
        body=dict(expectedRevision=current["revision"],reason="隔离演练发现风险")
        withdraw.call("POST",path+"/stop",body,403)
        if automatic:
            turn=lab.turn("已重复退款",session=uid(),userId=uid())
            assert turn["releaseId"]==gate["releaseId"]
            closed=await_value(lambda:stop.call("GET",path),lambda e:e["status"]=="rolled_back")
            member,action="system","rollback"
        else:
            closed=stop.call("POST",path+"/stop",body)
            assert closed["status"]=="stopped"
            member,action=stop.principal["id"],"stop"
        assert closed["activeBps"]==0
        rows=owner.call("GET","/team/audit?objectId="+exp+"&memberId="+member)["items"]
        assert len(rows)==1 and rows[0]["action"]==action and rows[0]["reason"]
        assert lab.turn(session=uid(),userId=uid())["releaseId"]==lab.release
        print("隔离候选停流后新会话恢复稳定版，审计身份、动作、次数通过。",action)


if __name__=="__main__":
    run()

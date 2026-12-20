"""010 AC-026 至 AC-028。使用独立工作区准备可逐笔核对的分母、时间边界与状态。"""
import argparse
from datetime import datetime,timedelta,timezone
import json
import sqlite3
from urllib.parse import urlencode

from tests.support.workflow import check_api
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab


def prepare(lab):
    other=lab.new_agent({"name":"空白 Agent"})
    now=datetime.now().astimezone()
    day=now.replace(hour=0,minute=0,second=0,microsecond=0)
    start=int(day.timestamp()*1000)
    end=int((day+timedelta(days=1)).timestamp()*1000)
    at=int(now.timestamp()*1000)
    def iso(ms):
        return datetime.fromtimestamp(ms/1000,timezone.utc).isoformat(timespec="milliseconds").replace("+00:00","Z")
    agent=lab.agent
    def get(**extra):
        query=urlencode({"agentId":agent,"from":start,"to":end,**extra})
        return check_api(lab,"GET","/overview?"+query)
    assert get()["requests"]["total"]==0
    with sqlite3.connect(lab.rt.dir/"workflows.sqlite3") as db:
        def put(table,state,parent=None,key=None,who=agent,when=at,**extra):
            key=key or uid()
            doc=dict(id=key,parentId=parent,agentId=who,status=state,createdAt=iso(when),**extra)
            db.execute(f"INSERT INTO quality_{table}(id,agent_id,parent_id,state,revision,created_ms,updated_ms,doc) VALUES(?,?,?,?,1,?,?,?)",
                       (key,who,parent,state,when,when,json.dumps(doc)))
            return key
        requests=[]
        sessions=[uid() for _ in range(7)]
        for i,status in enumerate(["succeeded","succeeded","failed","cancelled","running","succeeded","succeeded"]):
            ms=[start,at,at,at,end-1,start-1,end][i]
            requests.append(put("requests",status,sessions[i],when=ms,acceptedMs=ms,trafficSource="online",trafficPurpose="acceptance",releaseId=lab.release))
        put("steps","succeeded",requests[0],output=dict(degradation=dict(nodeId="verify")))
        put("steps","succeeded",requests[0],output=dict(degradation=dict(nodeId="emotion")))
        put("outcomes","succeeded",requests[1],runId=requests[1],evidenceId=uid())
        put("outcomes","succeeded",requests[0],runId=requests[0])
        ins=put("inspections","completed",sessions[0],endedAt=iso(start))
        put("findings","fail",ins)
        put("findings","fail",ins)
        known=put("inspections","completed",sessions[1],endedAt=iso(end-1))
        put("inspection_turns","checked",known,passedItems={"r":["核实业务"]})
        put("inspections","skipped",sessions[2],endedAt=iso(at))
        put("inspections","completed",sessions[3],endedAt=iso(end))
        candidate=uid()
        put("repairs","awaiting_confirmation",candidate,repairMode="confirm")
        put("repairs","completed",uid(),repairMode="auto")
        put("gates","completed",uid(),decision="blocked",candidateId=candidate)
        old=put("experiments","rolled_back",uid(),activeBps=0)
        exp=put("experiments","active",uid(),activeBps=100,candidateId=candidate)
        put("experiments","active",uid(),who=other,activeBps=700,candidateId=uid())
        approval=put("approvals","pending",exp,targetBps=1000,when=start-3600000)
        for n,arm in enumerate(("B","A","A","excluded")):
            put("exposures","executed",exp,key=requests[n],arm=arm)
        put("exposures","executed",old,arm="B",when=start-1)
        put("exposures","executed",exp,key=requests[4],arm="B",monitoringOnly=True)
        put("exposures","executed",exp,arm="B",when=end)
        db.commit()
        single=get()
        totals=single["requests"]
        assert totals==dict(total=5,terminal=4,succeeded=2,failed=1,cancelled=1,active=1,degraded=1,settled=1,debug=0,replay=0),totals
        assert single["inspections"]==dict(total=3,evaluated=2,problems=1,unknown=0,unscored=1),single
        assert single["repairs"]==dict(total=1,failed=0,completed=1)
        assert single["tasks"]["counts"]==dict(approval=1,review=2,repair=1,failed=1,blocked=1,rollback=1)
        assert single["tasks"]["items"][0]["id"]==old
        assert get(sort="time")["tasks"]["items"][0]["kind"]!="approval"
        assert get(type="approval")["tasks"]["items"][0]["id"]==approval
        traffic=single["experiments"]["items"]
        assert len(traffic)==1 and traffic[0]["activeBps"]==100 and traffic[0]["pendingBps"]==1000
        assert traffic[0]["exposures"]==3 and traffic[0]["candidateExposures"]==1,traffic
        assert get(agentId=other)["requests"]["total"]==0
        both=check_api(lab,"GET",f"/overview?from={start}&to={end}")
        assert sorted(r["activeBps"] for r in both["experiments"]["items"])==[100,700]
        for side in ["baseline","candidate"]:
            put("cases","completed",uid(),side=side)
        db.commit()
        assert get()["requests"]==dict(totals,replay=1)
        sessions=f"/agents/{agent}/sessions"
        session=check_api(lab,"POST",sessions,{"id":uid()},201)
        debug=check_api(lab,"POST",sessions+"/"+session["id"]+"/turns",{"id":uid(),"message":"调试验证"},202)
        assert lab.rt.wait(debug["runId"])["run"]["status"]=="succeeded"
        assert get()["requests"]==dict(totals,debug=1,replay=1)
        db.execute("UPDATE quality_approvals SET state='rejected' WHERE id=?",(approval,))
        db.commit()
        assert get(type="approval")["tasks"]["filtered"]==0
        for i in range(24):put("repairs","awaiting_confirmation",uid())
        db.commit()
        found=[x["id"] for page in (1,2,3) for x in get(type="repair",page=page)["tasks"]["items"]]
        assert len(found)==len(set(found))==25
    for query in ("from=9&to=9","from=9&to=10&sort=sql","from=9&to=10&page=0"):
        check_api(lab,"GET","/overview?"+query,status=400)
    return dict(agentId=agent,otherAgentId=other,counts=single["requests"],inspections=single["inspections"],
                tasks=single["tasks"]["counts"],experiments=traffic,other=700,paged=25)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--jar")
    args=parser.parse_args()
    with Lab(jar=args.jar) as lab:
        print(json.dumps(prepare(lab),ensure_ascii=False))

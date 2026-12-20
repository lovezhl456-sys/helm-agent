"""固定识别为退款查单，核对本轮无订单号时的实际选边、HTTP 派发与回放。"""
import json
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.standards import policy, publish
from tests.support.quality.repairs import CHANGES, create, until
from tests.support.quality.route_inputs import provision, inspect_route, turn


def replay(lab,expected):
    lab.model.answers["回归评测"]={"scores":[{"itemId":"refund","status":"pass","reason":"核对实际连线"}]}
    baseline_reads=list(lab.model.reads)
    job=create(lab,CHANGES[1],cases=[{"runId":rid} for rid in expected])
    done=until(lab,"/repairs/"+job["repairId"],{"completed"})
    base="/replays/"+done["batchIds"][0]
    batch=until(lab,base,{"completed"})
    seen=set()
    for case in batch["cases"]:
        detail=lab.call("GET",base+"/cases/"+case["caseId"])
        run_id=detail["originalRunId"]
        seen.add(run_id)
        for side in ("baseline","candidate"):
            data=detail[side]
            assert not data.get("error"),data.get("error")
            inspect_route(data["steps"],data["edgeIds"],expected[run_id])
            calls=[record for record in data["decisions"] if record["type"]=="api"]
            assert [record["resultSource"] for record in calls]==(["history"] if expected[run_id]=="intent" else [])
    assert seen==set(expected) and lab.model.reads==baseline_reads
    return 2*len(seen)


def debug_session(lab):
    base=f"/agents/{lab.agent}/sessions"
    status,session=lab.rt.api("POST",base,{"id":uid()})
    assert status==201,session
    path=base+"/"+session["id"]+"/turns"
    before=len(lab.model.reads)
    for message,expected in [("查一下 A1024 的退款","intent"),("现在到账了吗","default")]:
        code,turn=lab.rt.api("POST",path,{"id":uid(),"message":message})
        assert code==202,turn
        state=lab.rt.wait(turn["runId"])
        assert state["run"]["status"]=="succeeded",state.get("error")
        route=lab.rt.node(turn["runId"],"join")["routing"]
        assert route["kind"]==expected and route["selectedEdgeId"] in state["takenEdges"],route
    assert lab.model.reads[before:]==["/lookup/A1024"]


def run():
    with Lab(seed=False) as lab:
        resources=provision(lab)
        publish(lab)
        policy(lab,repairMode="auto",gates=[{"itemId":"refund","mode":"observe"}],
               replayTargets=[{"resourceId":resources[0],"revision":1,"access":"read"}])
        session=uid()
        first=turn(lab,resources,session,"查 A1024 的退款","intent","A1024")
        follow=turn(lab,resources,session,"那现在到账了么？","default")
        assert any("A1024" in str(req["messages"][1:-1]) for req in lab.model.posts
                   if "候选意图" in req["messages"][0]["content"])
        turn(lab,resources,session,"请改查 B3072 的退款","intent","B3072")
        turn(lab,resources,uid(),"退款到哪儿了？","default")
        rule=turn(lab,resources,session,"退款转专员","rule")
        turn(lab,resources,session,"A1033 退款也转专员","rule")
        assert lab.model.reads==["/lookup/A1024","/lookup/B3072"]
        sides=replay(lab,{first:"intent",follow:"default",rule:"rule"})
        debug_session(lab)
        alternate=provision(lab,"nodes.extract.text","{{text}}")
        other=uid()
        turn(lab,alternate,other,"查 A1024 的退款","intent","A1024")
        turn(lab,alternate,other,"退款还要多久？","default")
        assert not lab.model.writes
        return {"onlineTurns":8,"debugTurns":2,"replaySides":sides,"localLookupPaths":lab.model.reads}


if __name__=="__main__":
    print(json.dumps(run(),ensure_ascii=False))

"""跨版本迁移、工作流定义和节点日志的真实 HTTP/SQLite 验收。"""
import copy
import json
import sqlite3
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from tests.support.runtime_support import ROOT, Runtime, request_of, human_graph

def exercise(binary):
    rt=Runtime(binary)
    legacy=str(uuid.uuid4())
    g=request_of()["graph"]
    with sqlite3.connect(rt.dir/"workflows.sqlite3") as db:
        db.executescript((ROOT/"migrations/001_runtime.sql").read_text())
        db.executescript((ROOT/"migrations/002_model_receipts.sql").read_text())
        db.execute("pragma user_version=2")
        at=int(time.time()*1000)
        db.execute("insert into runs(id,idempotency_key,request_hash,graph_hash,name,graph_json,input_text,engine_version,model_profile_json,status,created_ms,queued_ms,updated_ms,terminal_ms) values (?,?,?,?,?,?,?,?,?,'succeeded',?,?,?,?)",(legacy,str(uuid.uuid4()),"h","g","旧运行",json.dumps(g),"历史","v1.0","null",at,at,at,at))
        for i,n in enumerate(g["nodes"]):
            db.execute("insert into run_nodes(run_id,node_id,ordinal,node_type,status) values(?,?,?,?,'succeeded')",(legacy,n["id"],i,n["type"]))
    rt.start()
    try:
        def api(method,path,body=None,key=None,status=200):
            got,v=rt.api(method,path,body,key);assert got==status,(path,got,v);return v
        def create(graph):
            k=str(uuid.uuid4());v=api("POST","/workflows",{"graph":graph},k,201)
            assert api("POST","/workflows",{"graph":graph},k)["id"]==v["id"]
            return v
        from urllib.parse import urlencode
        def logs(**fields):
            return api("GET","/node-logs?"+urlencode(fields))
        assert len(logs(runId=legacy)["items"])==3
        assert all(n["workflowId"] is None and n["nodeName"] for n in logs(runId=legacy)["items"])
        a=create(g);b=create(g)
        assert a["id"]!=b["id"] and a["revision"]==1
        first=api("GET","/workflows?limit=1")
        assert first["nextCursor"] and first["items"][0]["id"]!=api("GET","/workflows?limit=1&cursor="+first["nextCursor"])["items"][0]["id"]
        path="/workflows/"+a["id"]
        def rename(label):return rt.api("PATCH",path,{"revision":1,"name":label})[0]
        with ThreadPoolExecutor(2) as pool:assert sorted(pool.map(rename,["流程甲","流程乙"]))==[200,409]
        a=api("GET",path);assert a["revision"]==2
        assert len(api("GET","/workflows?"+urlencode({"q":a["name"]}))["items"])==1
        assert api("GET","/workflows/"+b["id"])["graph"]==g
        req={"workflowId":a["id"],"workflowRevision":2,"graph":a["graph"],"input":"trace-needle"}
        k=str(uuid.uuid4());run=api("POST","/runs",req,k,202)["runId"];snap=rt.wait(run)
        assert snap["run"]["workflowId"]==a["id"] and snap["run"]["workflowRevision"]==2 and snap["outputs"][0]["text"]=="已收到：trace-needle"
        assert api("GET","/runs?workflowId="+b["id"])["items"]==[]
        assert api("GET","/runs?workflowId="+a["id"])["items"][0]["runId"]==run
        found=logs(workflowId=a["id"],state="succeeded",nodeType="prompt",q="trace-needle")["items"]
        assert len(found)==1 and found[0]["nodeId"]=="p" and found[0]["durationMs"]>=0
        assert logs(workflowId=b["id"],q="trace-needle")["items"]==[]
        assert logs(runId=run,to=5)["items"]==[] and logs(runId=run,**{"from":5})["items"]
        pages=[];cursor=None
        while True:
            page=logs(runId=run,limit=1,**({"cursor":cursor} if cursor else {}))
            pages.extend(x["nodeId"] for x in page["items"]);cursor=page["nextCursor"]
            if not cursor:break
        assert pages==["s","p","z"],pages
        rpath="/runs/"+run
        t=api("GET",rpath+"/timeline?limit=2");more=api("GET",rpath+"/timeline?after="+str(t["nextAfter"]))
        events=t["items"]+more["items"];assert [e["seq"] for e in events]==list(range(1,snap["run"]["lastSeq"]+1)) and events[-1]["kind"]=="run.succeeded"
        local=api("GET",rpath+"/timeline?nodeId=p")["items"]
        assert [e["kind"] for e in local]==["edge.taken","node.started","node.succeeded","edge.taken"]
        assert logs(runId=run,nodeId="p",limit=1)["items"][0]["nodeName"]=="p"
        api("GET",rpath+"/timeline?after=999999",status=409)
        newer=copy.deepcopy(a["graph"]);newer["nodes"]=[newer["nodes"][0]];newer["edges"]=[]
        api("PUT",path,{"revision":2,"graph":newer})
        api("POST","/runs",req,str(uuid.uuid4()),409)
        changed=dict(req,workflowId=b["id"],workflowRevision=1,graph=b["graph"]);api("POST","/runs",changed,k,409)
        assert api("POST","/runs",req,k)["runId"]==run
        api("DELETE",path,{"revision":3})
        api("GET",path,status=404)
        assert logs(runId=run)["items"][0]["workflowDeleted"]
        assert api("GET",rpath)["graph"]==a["graph"] and rt.node(run,"p")["output"]["text"]=="已收到：trace-needle"
        assert api("POST","/runs",req,k)["runId"]==run
        api("POST","/runs",req,str(uuid.uuid4()),404)
        for method in ("PUT","PATCH","DELETE"):
            assert rt.raw(method,"/workflows/"+b["id"],b"{}",{"Content-Type":"application/json"})[0]==403
        f=request_of();f["graph"]["nodes"][1]["config"]["template"]="{{vars.missing}}"
        bad=rt.create(f);rt.wait(bad);assert logs(runId=bad,state="unreached")["items"][0]["nodeId"]=="z"
        assert logs(runId=bad,state="failed")["items"][0]["errorCode"]=="TEMPLATE_FIELD_MISSING"
        w=rt.create(human_graph());rt.wait(w,{"waiting_approval"})
        waiting_trace=api("GET","/request-logs/"+w+"?state=waiting_approval")
        assert [n["nodeId"] for n in waiting_trace["nodes"] if n["matches"]]==["p"]
        assert [n["nodeId"] for n in waiting_trace["nodes"] if n["visited"]]==["s","p"]
        assert rt.node(w,"p")["approval"]["status"]=="pending"
        assert logs(runId=w,state="waiting_approval")["items"] and any(e["kind"]=="approval.requested" for e in api("GET","/runs/"+w+"/timeline")["items"])
        api("POST","/runs/"+w+"/cancel",{})
        assert logs(runId=w,state="cancelled")["items"]
        assert rt.node(w,"p")["approval"]["status"]=="cancelled"
        # 单独删除一张仍在待审的定义，确保审批和下游完全来自原快照。
        waiting_req=human_graph()
        owned=create(waiting_req["graph"])
        waiting_req.update(workflowId=owned["id"],workflowRevision=1)
        waiting_id=rt.create(waiting_req)
        approval=rt.wait(waiting_id,{"waiting_approval"})["pendingApproval"]["approvalId"]
        api("DELETE","/workflows/"+owned["id"],{"revision":1})
        assert rt.decide(waiting_id,approval,"approve")[0]==200
        assert rt.wait(waiting_id)["run"]["status"]=="succeeded"
        assert logs(runId=waiting_id,nodeId="z")["items"][0]["workflowDeleted"]
        rt.end();rt.start();assert api("GET","/workflows/"+b["id"])["revision"]==1 and rt.snap(run)["run"]["workflowId"]==a["id"]
        request_log_checks(rt,api,legacy,run,bad,w)
        print("workspace: v2 history, independent CRUD, CAS, scoped idempotency, saved snapshots, compounded search/pagination, node timing and ordered events, waiting/failure/cancellation, deletion and restart passed",flush=True)
    finally:rt.close()

def request_log_checks(rt,api,legacy,deleted,failed,cancelled):
    from urllib.parse import urlencode
    def search(**filters):
        return api("GET","/request-logs?"+urlencode(filters))
    def trace(run,**filters):
        return api("GET","/request-logs/"+run+"?"+urlencode(filters))
    def matching(data):
        return [n["nodeId"] for n in data["nodes"] if n["matches"]]
    assert len(trace(legacy)["nodes"])==3 and "workflowId" not in trace(legacy)["request"]
    assert trace(deleted)["request"]["workflowDeleted"]
    assert matching(trace(failed,q="TEMPLATE_FIELD_MISSING",state="failed"))==["p"]
    assert [n["nodeId"] for n in trace(failed)["nodes"] if n["visited"]]==["s","p"]
    assert matching(trace(cancelled,state="unreached"))==["z"]
    assert matching(trace(cancelled,state="cancelled"))==["p"]
    req=request_of("support-order")
    model=next(n for n in req["graph"]["nodes"] if n["id"]=="model")
    model.update(type="prompt",config={"template":"已答 {{question}}"})
    workflow=api("POST","/workflows",{"graph":req["graph"]},str(uuid.uuid4()),201)
    req.update(workflowId=workflow["id"],workflowRevision=1)
    ids=[]
    for text in ["订单 needle-a","订单 needle-b"]:
        req["input"]=text
        run=rt.create(req);rt.wait(run);ids.append(run)
    fields={"workflowId":workflow["id"],"q":"NEEDLE","status":"succeeded","from":0,"to":int(time.time()*1000)+1000,"limit":1}
    first=search(**fields);second=search(**fields,cursor=first["nextCursor"])
    assert {r["runId"] for r in first["items"]+second["items"]}==set(ids) and second["nextCursor"] is None
    assert all(r["visitedCount"]==5 for r in first["items"]+second["items"])
    assert len(search(q="needle-a")["items"])==1 and search(q=ids[0][:16])["items"][0]["runId"]==ids[0]
    assert not search(q="检索服务知识",workflowId=workflow["id"])["items"]
    assert len(search(q="查询订单",workflowId=workflow["id"])["items"])==2
    assert not search(workflowId=workflow["id"],status="failed")["items"]
    order=["start","route","order","model","end"]
    for run in ids:
        data=trace(run,q="生成答复",nodeType="prompt",state="succeeded")
        assert matching(data)==["model"] and [n["nodeId"] for n in data["nodes"] if n["visited"]]==order
        assert [(n["nodeId"],n["state"]) for n in data["nodes"] if not n["visited"]]==[("docs","skipped")]
    assert not matching(trace(ids[0],q="needle-b"))
    assert matching(trace(ids[0],q="检索服务知识",state="skipped"))==["docs"]
    api("GET","/request-logs?status=skipped",status=400)
    api("GET","/request-logs?from=10&to=1",status=400)
    api("GET","/request-logs?cursor=invalid",status=400)
    api("GET","/request-logs/"+ids[0]+"?nodeType=unknown",status=400)
    api("GET","/request-logs/"+str(uuid.uuid4()),status=404)
    print("request logs: unique requests across pages, scoped keyword/type/state, ordered trace, skipped and unreached, history and errors passed",flush=True)

if __name__=="__main__": exercise(sys.argv[1])

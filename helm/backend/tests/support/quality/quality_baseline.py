"""构造版本 4 的隔离示例，核对升级时既有工作流、断点、事件与审批。"""
import argparse
import json
import shutil
import sqlite3
import uuid
import hashlib
from pathlib import Path
from tests.support.runtime_support import Runtime, ROOT, human_graph, request_of, await_value
from tests.support.quality.quality_fixtures import QualityModel

JAR = ROOT / "target/model-ui-service.jar"

def start(runtime, jar):
    shutil.copy2(jar, runtime.dir / "acceptance-service.jar")
    runtime.start()

def summary(rt):
    counts = {table:rt.sql("select count(*) from " + table)[0][0]
              for table in ("workflows","agents","agent_sessions","agent_turns","runs","run_nodes","taken_edges","run_events","model_calls","approvals")}
    frozen = [rt.sql(query) for query in (
        "select id,graph_json,input_text,workflow_revision,outputs_json from runs order by id",
        "select run_id,node_id,input_json,output_json from run_nodes order by run_id,ordinal",
        "select run_id,edge_id from taken_edges order by run_id,edge_id",
        "select run_id,node_id,status,response_text from model_calls order by run_id,node_id",
        "select agent_id,opening from agent_sessions order by id",
        "select id,revision,graph_hash from workflows order by id")]
    return {"counts":counts,"graphDigest":hashlib.sha256(json.dumps(frozen).encode()).hexdigest()}

def baseline(old, out=None, upgrade=None):
    mock=QualityModel()
    rt=Runtime("deploy/java-test-service.sh",mock)
    try:
        start(rt, old)
        assert rt.sql("pragma user_version")==[(4,)]
        agent,sid,turn=(str(uuid.uuid4()) for _ in range(3))
        path="/agents/"+agent
        assert rt.api("POST","/agents",dict(id=agent,config=dict(name="老版工作流",persona="核实订单",opening="你好")))[0]==201
        assert rt.api("POST",path+"/sessions",dict(id=sid))[0]==201
        old_turn=rt.api("POST",path+"/sessions/"+sid+"/turns",dict(id=turn,message="核实退款状态"))[1]
        assert rt.wait(old_turn["runId"])["run"]["status"]=="succeeded"
        history=rt.create(request_of())
        rt.wait(history)
        human=rt.create(human_graph())
        pending=rt.wait(human,{"waiting_approval"})["pendingApproval"]["approvalId"]
        req=request_of()
        req["graph"]["edges"][0]["breakpoint"]={"mode":"always"}
        paused=rt.create(req)
        await_value(lambda:rt.snap(paused),lambda x:x.get("pendingBreakpoint"))
        before=summary(rt)
        rt.end()
        if out:
            out=Path(out)
            out.mkdir(exist_ok=True,parents=True)
            shutil.copy2(rt.dir/'workflows.sqlite3',out/'v4.sqlite3')
            (out/"summary.json").write_text(json.dumps(before,ensure_ascii=False))
        if upgrade:
            start(rt, upgrade)
            assert rt.sql("pragma user_version")==[(8,)]
            assert not rt.sql("pragma foreign_key_check")
            assert summary(rt)==before
            assert rt.snap(history)["run"]["status"]=="succeeded"
            assert rt.api("GET",path+"/sessions/"+sid)[0]==200
            breakpoint=rt.snap(paused)["pendingBreakpoint"]["edgeId"]
            assert rt.api("POST","/runs/"+paused+"/breakpoints/"+breakpoint+"/release",{})[0]==200
            assert rt.wait(paused)["run"]["status"]=="succeeded"
            assert rt.decide(human,pending,"approve")[0]==200
            assert rt.wait(human)["run"]["status"]=="succeeded"
            rt.end()
            rt.start()
            assert rt.sql("pragma user_version")==[(8,)]
        return before
    finally:
        rt.close()
        mock.close()

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("old",type=Path)
    parser.add_argument("--save",dest="out")
    parser.add_argument("--upgrade",type=Path)
    print(json.dumps(baseline(**vars(parser.parse_args()))))

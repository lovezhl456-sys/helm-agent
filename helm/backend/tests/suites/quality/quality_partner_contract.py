"""SC-010 仅对静态样例做双向字段校验，无远程接入。"""
from tests.paths import QUALITY_FIXTURES
import copy, json, re, socket
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

EVENT_PATH=QUALITY_FIXTURES / "partner.json"

def validate(row,template,prefix=""):
    for name,value in template.items():
        path=prefix+name
        if name not in row or type(value) is not type(row[name]) or row[name] in ("",None,[]):
            raise ValueError(path)
        if isinstance(value,dict):validate(row[name],value,path+".")
        if name.endswith("At") and not datetime.fromisoformat(row[name].replace("Z","+00:00")).tzinfo:
            raise ValueError(path)
    if not prefix:
        if row["environment"]!="isolated" or row["trace"]["resultSource"]!="simulated":raise ValueError("environment")
        if row["releaseId"]!=row["exposure"]["releaseId"]:raise ValueError("exposure.releaseId")
        if not re.fullmatch(r"sha256:[a-f0-9]{64}",row["artifactDigest"]):raise ValueError("artifactDigest")
        if not all(isinstance(x,str) and x for x in row["trace"]["instancePath"]):raise ValueError("trace.instancePath")
    return row

def ingest(store,row,key):
    old=store.setdefault((row["sourceSystem"],row[key]),copy.deepcopy(row))
    if old!=row:raise ValueError(key)
    return old

def run():
    sample=json.loads(EVENT_PATH.read_text())
    contract=(EVENT_PATH.parents[3]/"specs/009-agent-quality-loop/contracts/api.md").read_text()
    template=json.loads(re.findall(r"```json\n(.*?)\n```",contract,re.S)[-1])
    with patch.object(socket.socket,"connect",side_effect=AssertionError("禁止访问网络")) as network:
        events,commands={},{}
        event=validate(sample,template)
        for _ in range(2):assert ingest(events,event,"eventId")==event
        assert len(events)==1
        for missing in ("externalAgentId","externalRunId","sourceRevision","trace.instancePath","trace.attemptId",
                        "trace.responseRef","outcome.operationId","exposure.stageId","exposure.executedAt"):
            row=copy.deepcopy(event)
            parts=missing.split(".")
            (row if len(parts)==1 else row[parts[0]]).pop(parts[-1])
            try:validate(row,template)
            except ValueError as err:assert str(err)==missing
            else:raise AssertionError(missing)
        try:ingest(events,dict(event,sourceRevision=99),"eventId")
        except ValueError:pass
        else:raise AssertionError("同号异文未被拒绝")
        mapping={"agentId":"externalAgentId","runId":"externalRunId","sourceRevision":"sourceRevision",
                 "correlationId":"correlationId","sessionId":"sessionId","turnId":"turnId","environment":"environment",
                 "trace":"trace","outcome":"outcome","exposure":"exposure"}
        domain={k:sample[v] for k,v in mapping.items()}
        assert {**sample,**{v:domain[k] for k,v in mapping.items()}}==sample
        for kind in ("build","isolated_test","approve","ramp","rollback"):
            cmd=dict(sourceSystem=event["sourceSystem"],commandId="c-"+kind,correlationId=event["correlationId"],
                     kind=kind,targetRevision=event["sourceRevision"],artifactDigest=event["artifactDigest"],
                     environment=domain["environment"])
            if kind=="ramp":cmd.update(approvalId="approval-1",stageId=event["exposure"]["stageId"],targetBps=500)
            if kind=="rollback":cmd.update(targetBps=0)
            for _ in range(2):ingest(commands,cmd,"commandId")
            receipt=dict(commandId=cmd["commandId"],status="applied",effectiveAt=event["occurredAt"],
                         actualRevision=cmd["targetRevision"],evidenceRef=event["eventId"],source="simulated")
            assert receipt["actualRevision"]==domain["sourceRevision"]
            assert (cmd["sourceSystem"],receipt["evidenceRef"]) in events
        assert len(commands)==5 and network.call_count==0
        return {"static":True,"facts":len(events),"commands":len(commands),"networkRequests":0,"negativeCases":10}
if __name__=="__main__":print(run())

"""R07、R09、R11。仅用隔离 Java 服务，验证身份、图修订、回放和接口版本。"""
import json
from tests.support.identity import stamp, uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.standards import publish, policy
from tests.support.quality.repairs import create, until
from tests.support.agent_workspace import graph
from tests.support.runtime_support import request_of


def identity(lab):
    session = uid()
    def send(value, message, identity=None, status=202):
        body = dict(message=message, channel="support", turnId=identity or uid(), occurredAt=stamp())
        if value is not None:
            body["userId"] = value
        return lab.call("POST", f"/agents/{lab.agent}/sessions/{session}/turns", body,
                        code=status, source=True)
    first = send("first", "合成订单 DEMO-ONE")
    lab.wait(first["runId"])
    lab.rt.end()
    lab.rt.start()
    for other in ("second", None):
        rejected = send(other, "请接着查", status=409)
        assert rejected["error"]["code"] == "SESSION_USER_MISMATCH"
    same = lab.wait(send("first", "请接着查")["runId"])
    assert "DEMO-ONE" in json.dumps(same["calls"])
    session = uid()
    fresh = lab.wait(send("second", "另一个订单")["runId"])
    assert "DEMO-ONE" not in json.dumps(fresh["calls"])
    session = uid()
    turn = uid()
    value = 2**53
    one = send(value, "大整数", turn)
    lab.wait(one["runId"])
    assert send(value, "大整数", turn)["runId"] == one["runId"]
    conflict = send(value+1, "大整数", turn, 409)
    assert conflict["error"]["code"] == "IDEMPOTENCY_CONFLICT"


def graph_precision(lab):
    raw = request_of()
    g = raw["graph"]
    rule = dict(kind="rule", field="question", op="eq", value=2**53, priority=2)
    g["edges"][0]["route"] = rule
    g["edges"].append({"id":"e3", "from":"s", "to":"z", "port":"next", "route":{"kind":"default"}})
    code, saved = lab.rt.api("POST", "/workflows", {"graph":g}, uid())
    assert code == 201, saved
    key = uid()
    code, accepted = lab.rt.submit(raw, key)
    assert code == 202, accepted
    lab.rt.wait(accepted["runId"])
    rule["value"] += 1
    assert lab.rt.submit(raw, key)[0] == 409
    linked = dict(raw, workflowId=saved["id"], workflowRevision=1)
    assert lab.rt.submit(linked, uid())[0] == 409
    url = "/workflows/" + saved["id"]
    code, updated = lab.rt.api("PUT", url, dict(graph=g, revision=1))
    assert code == 200 and updated["revision"] == 2, updated
    actual = lab.rt.api("GET", url)[1]["graph"]["edges"][0]["route"]["value"]
    assert actual == 2**53+1, actual
    g["edges"][0]["route"] = dict(reversed(list(rule.items())))
    assert lab.rt.api("PUT", url, dict(graph=g, revision=2))[1]["revision"] == 2


def pinned_lookup(lab, authenticated):
    asset = uid()
    # 在回环接收端核对旧版凭据。只记录是否一致，不保存凭据原文。
    handler = lab.model.server.RequestHandlerClass
    checked = []
    class Lookup(handler):
        def do_GET(self):
            version = "v2" if self.path.startswith("/v2") else "v1"
            expected = "Bearer test-only-read-"+version if authenticated else None
            checked.append(self.headers.get("Authorization") == expected)
            if not checked[-1]:
                return self.send_json({"error":"unexpected authorization"}, 403)
            super().do_GET()
    lab.model.server.RequestHandlerClass = Lookup
    def write(method, path, body):
        status, result = lab.rt.api(method, path, body, uid())
        assert 200 <= status < 300, (status, result)
        return result
    definition = dict(name="查单", method="GET", url=lab.model.url+"/orders", auth={"mode":"bearer" if authenticated else "none"},
                      inputs=[{"name":"order","type":"integer","target":"order","in":"query"}],
                      outputs=[dict(name="status",type="string",path="status")])
    write("POST", "/http-apis", dict(id=asset,definition=definition,**({"secret":"test-only-read-v1"} if authenticated else {})))
    def bind(value):
        return {"order":dict(source="literal",value=value)}
    g = graph("查单","{{apiResult.status}}")
    g["nodes"].append(dict(id="lookup",type="api",x=100,y=0,
                          config={"apiId":asset,"bindings":bind(2**53)}))
    g["edges"] = [{"id":x+"_"+y,"from":x,"to":y,"port":"next"} for x,y in [("in","lookup"),("lookup","out")]]
    flow = write("POST","/workflows",dict(graph=g))
    lab.agent = lab.new_agent(dict(flows=[dict(workflowId=flow["id"],intent="refund",priority=1,description="查询")]))
    lab.release = lab.register(lab.agent)
    publish(lab)
    policy(lab, repairMode="auto", gates=[dict(itemId="refund",mode="must")],
           replayTargets=[dict(resourceId=asset,revision=1,access="read")])
    lab.model.intent = "refund"
    lab.model.answers["回归评测"] = dict(scores=[dict(itemId="refund",status="pass",reason="仅测试回放")])
    old = lab.wait(lab.turn("查单")["runId"])
    assert old["request"]["status"] == "succeeded"
    node = next(x["nodeId"] for x in old["calls"] if x["targetId"] == asset)
    original = [dict(runId=old["request"]["runId"])]
    patch = dict(objectKind="api",fieldPath="bindings",nodeId=node,after=bind(2**53+1))
    repair = create(lab,patch,cases=original)
    job = until(lab,"/repairs/"+repair["repairId"],{"completed"})
    def replay(selected):
        body = dict(candidateId=job["candidateId"],baselineReleaseId=lab.release,cases=original,selectedNodes=selected)
        batch = lab.call("POST","/agents/"+lab.agent+"/replays",body)
        path = "/replays/"+batch["batchId"]
        result = until(lab,path,{"completed"})
        case = lab.call("GET",path+"/cases/"+result["cases"][0]["caseId"])
        assert not any(case[k].get("error") for k in ("baseline","candidate")), [case[k].get("error") for k in ("baseline","candidate")]
        return [next(x for x in case[k]["decisions"] if x["type"]=="api") for k in ("baseline","candidate")]
    base, trial = replay(["answer"])
    assert base["resultSource"] == "history"
    assert trial["historicalInputMd5"] != trial["inputMd5"] and trial["reason"] == "changed"
    assert trial["resultSource"] == "executed" and lab.model.reads[-1].endswith(str(2**53+1))
    path = "/http-apis/"+asset
    write("PUT",path,dict(revision=1,definition=dict(definition,name="另一个版本",url=lab.model.url+"/v2"),
                         **({"secret":"test-only-read-v2"} if authenticated else {})))
    assert lab.rt.api("POST",path+"/debug",dict(revision=1,values={"order":1}))[0] == 409
    assert lab.wait(lab.turn("查单")["runId"])["request"]["status"] == "succeeded"
    before = len(lab.model.reads)
    calls = replay([node])
    assert all(c["reason"]=="selected" and c["resultSource"]=="executed" for c in calls)
    assert lab.model.reads[before:] == [f"/orders?order={x}" for x in (2**53,2**53+1)]
    assert checked and all(checked) and not lab.model.writes
    lab.model.server.RequestHandlerClass = handler


def run():
    with Lab() as lab:
        identity(lab)
        graph_precision(lab)
        for authenticated in (True, False):
            pinned_lookup(lab, authenticated)
    return dict(issues=["R07","R09","R11"], crossUserRejected=True, distinctIntegers=True, pinnedRead=["bearer-v1","none"])


if __name__ == "__main__":
    print(run())

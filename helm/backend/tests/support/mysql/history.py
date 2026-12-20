"""用应用生成待审批与已结算的历史。仅使用线程本地替身，不调用真实模型和真实业务。"""
from contextlib import closing
import json
from pathlib import Path
import secrets
import sqlite3
from tests.support.authoring_fixture import AuthoringFixture
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.experiments import create
from tests.support.runtime_support import await_value, request_of, human_graph


def long_request():
    request = request_of()
    nodes, edges = request["graph"]["nodes"], request["graph"]["edges"]
    ids = {node["id"]: "N" * 191 + str(i) for i, node in enumerate(nodes)}
    for node in nodes:
        node["id"] = ids[node["id"]]
    for i, edge in enumerate(edges):
        edge.update(id="E" * 191 + str(i), to=ids[edge["to"]])
        edge["from"] = ids[edge["from"]]
    return request


def submit_experiment(lab):
    experiment, baseline = create(lab, "user_hash", [{"targetBps": 100}, {"targetBps": 10000}])
    path = "/experiments/" + experiment
    live = lab.call("GET", path)
    pending = lab.call("POST", path + "/approvals", {
        "stageId": live["nextStageId"], "fromBps": 0, "targetBps": 100,
        "expectedRevision": live["revision"], "reportDigest": live["reportDigest"]})
    assert lab.call("GET", path)["activeBps"] == 0
    # 仅留待批申请，不代替人员作决定。
    return dict(experiment=experiment, approval=pending["approvalId"], agent=lab.agent, **baseline)


def prepare(destination):
    destination = Path(destination)
    if destination.exists():
        raise ValueError("拒绝覆盖原有快照。")
    with Lab() as lab:
        rt = lab.rt
        evidence = submit_experiment(lab)
        def api(method, path, body, expected):
            code, obj = rt.api(method, path, body, uid())
            assert code == expected, (path, code, obj.get("error"))
            return obj

        session = f"/agents/{lab.agent}/sessions/" + api("POST", f"/agents/{lab.agent}/sessions", {"id":uid()}, 201)["id"]
        turns = []
        for message in ("退款了吗", "订单号 A1024", "有凭据吗"):
            run = api("POST", session + "/turns", dict(id=uid(), message=message), 202)["runId"]
            assert rt.wait(run)["run"]["status"] == "succeeded"
            turns.append(run)
        evidence.update(session=session, turns=turns)
        sample = long_request()
        run = rt.create(sample)
        assert rt.wait(run)["run"]["status"] == "succeeded"
        waiting = rt.create(human_graph())
        hold = rt.wait(waiting, {"waiting_approval"})["pendingApproval"]["approvalId"]
        pause = request_of()
        pause["graph"]["edges"][0]["breakpoint"] = {"mode": "always"}
        paused = rt.create(pause)
        await_value(lambda: rt.snap(paused), lambda r: r.get("pendingBreakpoint"))
        evidence.update(waiting=waiting, hold=hold, paused=paused, long=run)
        tool = AuthoringFixture()
        try:
            server = api("POST", "/mcp/servers", {"name": "版本工具", "endpoint": tool.url + "/mcp",
                         "tools":[tool.echo], "token": secrets.token_hex(20)}, 200)
            api("PUT", "/mcp/servers/"+server["id"], {"revision":server["revision"], "name": "版本工具",
                "endpoint": tool.url+"/mcp", "tools":[tool.echo], "token":secrets.token_hex(20)}, 200)
        finally:
            tool.close()
        for index in range(3):
            definition = dict(name="合成查询" + str(index), method="GET", url=lab.model.url+"/lookup",
                timeoutMs=1000, auth={"mode":"bearer"}, inputs=[], outputs=[
                    dict(name="state", type="string", path="status", required=True)])
            api("POST", "/http-apis", dict(id=uid(), definition=definition, secret=secrets.token_hex(32)), 201)
        lib = api("POST", "/knowledge-bases", {"name":"退款说明书","tags":["售后"]}, 201)
        api("POST", "/knowledge-bases/"+lib["id"]+"/faqs", dict(revision=1, question="退款",answer="以到账回执为准",tags=["退款"]),201)
        category = api("POST", "/catalog/knowledge/categories", {"name":"帮助中心"}, 201)
        api("POST", "/catalog/knowledge/assign", dict(items=[dict(id=lib["id"], expected="")], categoryId=category["id"]), 200)
        evidence.update(library=lib["id"], category=category["id"])
        rt.end()
        with closing(sqlite3.connect(rt.dir/"workflows.sqlite3")) as src, closing(sqlite3.connect(destination)) as db:
            src.backup(db)
            db.execute("PRAGMA journal_mode=DELETE")
            # 旧库允许负 rowid、零和断号。模拟非连续主键与宽整数，全部只作用于专用副本。
            for table in ("agent_turns", "http_asset_heads", "taken_edges"):
                keys = db.execute("SELECT rowid FROM "+table+" ORDER BY rowid LIMIT 3").fetchall()
                for (key,), new in zip(keys, [-7, 0, 3]):
                    db.execute("UPDATE "+table+" SET rowid=? WHERE rowid=?", (new, key))
            db.execute("INSERT INTO agent_scoped_sessions VALUES(?,?)",
                       ("debug:"+uid(),'{"longNumber":9007199254740993,"nil":null,"zero":0,"empty":""}'))
            db.commit()
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
            evidence["ordered"]=[row[0] for row in db.execute("SELECT id FROM http_asset_heads ORDER BY rowid DESC")]
        destination.chmod(0o600)
        return evidence


def check(api, evidence):
    def get(url):
        code, data = api("GET", url)
        assert code == 200, (url, code, data.get("error"))
        return data
    exp=get("/quality/experiments/"+evidence["experiment"])
    assert exp["activeBps"]==0 and exp["routingMode"]=="user_hash"
    assert exp["pendingApproval"]["approvalId"]==evidence["approval"] and exp["pendingApproval"]["targetBps"]==100
    assert get("/quality/gates/"+evidence["gateId"])["decision"]=="pass"
    assert get("/quality/replays/"+evidence["batchId"])["targetStandardVersion"]==evidence["standardVersion"]
    assert get("/runs/"+evidence["waiting"])["pendingApproval"]["approvalId"]==evidence["hold"]
    assert get("/runs/"+evidence["paused"])["pendingBreakpoint"]["edgeId"]=="e1"
    assert [r["runId"] for r in get(evidence["session"])["turns"]]==evidence["turns"]
    run=get("/runs/"+evidence["long"])
    assert run["run"]["status"]=="succeeded"
    assert get("/catalog/knowledge/items?category="+evidence["category"])["items"][0]["id"]==evidence["library"]
    assert [v["id"] for v in get("/http-apis")["items"]]==evidence["ordered"]
    assert len(get("/mcp/servers")["items"])==1
    print("历史审批保持 1% 待批、实际 0%，已核准入、审批节点、断点、同序回合、分类、API 顺序和 MCP。")

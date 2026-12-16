"""012 AC-010 / AC-011。只操作 mysql_support 新建的独立数据库和 Lab 的回环进程。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import argparse
import http.client
import json
import re
import threading
import time

from quality_support import Lab, stamp, uid
from quality_us7 import setup_write
from runtime_support import await_value, human_graph, request_of
from team_acceptance import Member, enable as enable_team
from mysql_support import attach, dbsql, enable


def isolated(**settings):
    lab = Lab(seed=False)
    lab.rt.extra_env.update(settings)
    try:
        enable(lab.rt)
    except Exception:
        lab.__exit__(None, None, None)
        raise
    return lab


def scalar(lab, query):
    return dbsql(query, lab.rt.mydb).strip()


def counts(lab, *queries):
    return tuple(map(int, scalar(lab, "SELECT " + ",".join(f"({q})" for q in queries)).split()))


def simultaneous(fn, names, first=None):
    gate = threading.Barrier(len(names), timeout=6)

    def request(name):
        gate.wait()
        if first is not None and name != first:
            time.sleep(0.025)
        return fn(name)

    with ThreadPoolExecutor(len(names)) as pool:
        return list(pool.map(request, names))


def wait_at(rt, stage):
    flag = rt.dir / 'barrier-reached'
    await_value(lambda: flag.read_text() if flag.exists() else "", lambda s: s == stage, timeout=12)


def restart(rt, stage=None):
    rt.end()
    (rt.dir / 'barrier-resume').unlink(missing_ok=True)
    rt.start(barrier=stage)


def turn_request(lab, message):
    path = f"/agents/{lab.agent}/sessions/{uid()}/turns"
    body = dict(message=message, turnId=uid(), occurredAt=stamp(), channel="support")
    key = uid()

    def send():
        data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        headers = {"Content-Type":"application/json", "Origin":lab.rt.origin, "Idempotency-Key":key,
                   **lab.signed("POST", path, data, key)}
        code, _, raw = lab.rt.raw("POST", "/quality"+path, data, headers)
        result = json.loads(raw)
        assert code == (202 if "runId" in result else 429), (code, result.get("error", {}).get("code"))
        return result
    return send


def resolve(rt, rid):
    item = rt.wait(rid, {"waiting_approval"})["pendingApproval"]
    assert rt.decide(rid, item["approvalId"], "approve")[0] == 200
    assert rt.wait(rid)['run']['status'] == "succeeded"


def inventory(lab):
    return counts(lab, "SELECT COUNT(*) FROM runs WHERE terminal_ms IS NULL",
                  "SELECT COUNT(*) FROM runs", "SELECT COUNT(*) FROM run_events WHERE seq=1",
                  "SELECT COUNT(*) FROM quality_requests", "SELECT COUNT(*) FROM quality_commands WHERE operation_no=2",
                  "SELECT COUNT(*) FROM team_audit")


def last_slot():
    # 在原共享 34 条上限下复验最后一个名额的严格排他。默认双向保留另见 run_capacity.py。
    with isolated(MODEL_UI_RUN_TOTAL_LIMIT="34") as lab:
        setup_write(lab)
        rt = lab.rt
        with ThreadPoolExecutor(8) as pool:
            runs = list(pool.map(lambda _: rt.create(human_graph()), range(33)))
            list(pool.map(lambda rid: rt.wait(rid, {"waiting_approval"}), runs))
        assert inventory(lab)[:3] == (33, 33, 33)
        orders = []
        for first in ["workflow", "agent", "workflow", "agent"]:
            key, graph = uid(), human_graph()
            online = turn_request(lab, "等待人工")
            before = inventory(lab)
            agents = before[3]
            initial_posts = len(lab.model.posts)
            assert before[0] == 33 and agents == before[4]

            def submit(kind):
                if kind == "agent":
                    result = online()
                else:
                    status, result = rt.submit(graph, key)
                    assert status in {202, 429}, (status, result.get("error"))
                return result

            # 由第三个数据库连接短暂持有写闸，两个 HTTP 请求都已进入、等待同一个名额。
            marker = "race" + uid()
            with ThreadPoolExecutor(2) as pool:
                hold = pool.submit(scalar, lab, f"""START TRANSACTION;
                    SELECT singleton_id FROM helm_write_authority WHERE singleton_id=1 FOR UPDATE;
                    SELECT GET_LOCK('{marker}',0); SELECT SLEEP(1.8); COMMIT;
                    SELECT RELEASE_LOCK('{marker}');""")
                await_value(lambda: scalar(lab, f"SELECT IS_USED_LOCK('{marker}') IS NOT NULL"), lambda x: x == "1", timeout=4)
                pair = pool.submit(simultaneous, submit, ["workflow", "agent"], first)
                # 同时看到两个 JDBC 会话在等写权行，排除仅在进程内排队的假阳性。
                lock_query="""SELECT COUNT(DISTINCT w.REQUESTING_THREAD_ID) FROM performance_schema.data_lock_waits w
                    JOIN performance_schema.data_locks l ON w.REQUESTING_ENGINE_LOCK_ID=l.ENGINE_LOCK_ID
                    JOIN performance_schema.threads t ON t.THREAD_ID=w.REQUESTING_THREAD_ID
                    WHERE l.OBJECT_SCHEMA=DATABASE() AND l.OBJECT_NAME='helm_write_authority'
                    AND t.PROCESSLIST_USER='helm_test' AND t.PROCESSLIST_INFO LIKE '%FOR UPDATE%'"""
                await_value(lambda: int(scalar(lab,lock_query)),lambda n: n>=2,timeout=2.5)
                ordinary, signed = pair.result()
                hold.result()

            assert ("runId" in ordinary) != ("runId" in signed), (ordinary, signed)
            winner, loser = (("workflow", "agent") if "runId" in ordinary else ("agent", "workflow"))
            accepted, rejected = (ordinary, signed) if winner == "workflow" else (signed, ordinary)
            assert rejected.get("error", {}).get("code") == "RUN_CAPACITY", rejected
            rid = accepted["runId"]
            rt.wait(rid, {"waiting_approval"})
            expected = agents + (winner == "agent")
            assert inventory(lab) == (34, before[1]+1, before[2]+1, expected, expected, before[5]), inventory(lab)
            assert len(lab.model.posts) - initial_posts == (winner == "agent")
            assert not lab.model.writes
            resolve(rt, rid)
            retry = submit(loser)
            assert "runId" in retry and retry["runId"] != rid
            resolve(rt, retry["runId"])
            assert inventory(lab) == (33, before[1]+2, before[2]+2, agents+1, agents+1, before[5])
            orders.append(winner)
        assert set(orders) == {"workflow", "agent"}, orders
        return dict(pending=33, contenders=2, accepted=1, total=34, refused="429 RUN_CAPACITY",
                    winners=orders, retries=4, excessFirstEvents=0, excessReceipts=0, excessCalls=0)


def competition():
    with isolated() as lab:
        setup_write(lab)
        rt = lab.rt
        key, body = uid(), human_graph()
        prior = inventory(lab)
        values = simultaneous(lambda _: rt.submit(body, key), range(8))
        assert sorted(s for s, _ in values) == [200]*7 + [202]
        runs = {v["runId"] for _, v in values}
        assert len(runs) == 1
        rid = runs.pop()
        assert rt.submit(request_of(), key)[0] == 409
        assert inventory(lab)[1:3] == (prior[1]+1, prior[2]+1)
        choices = []
        for first in ["approve", "reject"]:
            if choices:
                rid = rt.create(human_graph())
            aid = rt.wait(rid, {"waiting_approval"})["pendingApproval"]["approvalId"]
            decisions = simultaneous(lambda op: rt.decide(rid, aid, op), ["approve", "reject"], first)
            assert sorted(v[0] for v in decisions) == [200, 409]
            chosen = next(v[1]["status"] for v in decisions if v[0] == 200)
            final = rt.wait(rid)
            if chosen == "approved":
                assert final["run"]["status"] == "succeeded"
            else:
                assert chosen == "rejected" and final["error"]["code"] == "APPROVAL_REJECTED"
            assert counts(lab, f"SELECT COUNT(*) FROM approvals WHERE id='{aid}' AND status='{chosen}'",
                          f"SELECT COUNT(*) FROM run_events WHERE run_id='{rid}' AND kind='approval.resolved'",
                          f"SELECT COUNT(*) FROM run_events WHERE run_id='{rid}' AND kind='node.started' AND node_id='p'") == (1,1,1)
            choices.append(chosen)
        assert set(choices) == {"approved", "rejected"}
        restart(rt, "worker-claim")
        online = turn_request(lab, "只办一笔")
        queued = online()["runId"]
        wait_at(rt, "worker-claim")
        await_value(lambda: len(set(re.findall(r"WORKER_CLAIM_READY (\d+)", rt.log.read_text()))), lambda n: n == 2)
        assert inventory(lab)[0] == 1 and rt.snap(queued)["run"]["status"] == "queued"
        (rt.dir / "barrier-resume").touch()
        assert lab.wait(queued)["request"]["status"] == "succeeded"
        assert online()["runId"] == queued
        assert len(lab.model.writes) == 1
        assert counts(lab, f"SELECT COUNT(*) FROM run_events WHERE run_id='{queued}' AND kind='run.started'",
                      f"SELECT COUNT(*) FROM run_nodes WHERE run_id='{queued}' AND node_type='api' AND status='succeeded'",
                      f"SELECT COUNT(*) FROM run_events e JOIN run_nodes n ON n.run_id=e.run_id AND n.node_id=e.node_id WHERE e.run_id='{queued}' AND e.kind='node.started' AND n.node_type='api'") == (1, 1, 1)
        constraints = set(scalar(lab, """SELECT DISTINCT constraint_name FROM information_schema.table_constraints
                WHERE constraint_schema=DATABASE() AND enforced='YES' AND constraint_name IN
                ('runs_idempotency','one_pending_approval','approvals_run_node','run_nodes_ordinal',
                 'ck_core_run_status','ck_core_run_terminal','ck_core_approval_status','ck_core_approval_decided',
                 'ck_core_node_status')""").split())
        assert len(constraints) == 9, constraints
        # 同一事务中构造反例并随即回滚，直接核实数据库强制执行约束。
        errors = []
        for change, expected in [("status='impossible'", "3819"), (f"idempotency_key='{key}'", "1062")]:
            try:
                scalar(lab, f"START TRANSACTION; UPDATE runs SET {change} WHERE id='{rid}'; ROLLBACK;")
            except RuntimeError as failure:
                assert expected in str(failure)
                errors.append(int(expected))
            else:
                raise AssertionError("非法状态或重复请求键被数据库接纳")
        return dict(sameKey=8, runs=1, changedBody=409, approvals=choices, workers=2, writes=1,
                    checks=sorted(constraints), rejectedSql=errors)


def lease_info(lab, run):
    return scalar(lab, f"""SELECT state,lease_epoch,lease_owner IS NOT NULL,lease_until_ms IS NOT NULL,
        JSON_EXTRACT(doc,'$.attempt'),IFNULL(lease_owner=JSON_UNQUOTE(JSON_EXTRACT(doc,'$.owner')),0),
        IFNULL(lease_until_ms=JSON_EXTRACT(doc,'$.leaseUntil'),0) FROM quality_jobs WHERE id='{run}'""").split()


def disconnect(rt, run):
    seen = []
    with closing(http.client.HTTPConnection("127.0.0.1", rt.port, timeout=10)) as conn:
        conn.request("GET", f"/api/model-ui/v1/runs/{run}/events?after=0")
        with conn.getresponse() as response:
            assert response.status == 200
            while True:
                line = response.readline()
                assert line, "SSE 在等待人工前意外断开"
                if line.startswith(b"id: "):
                    current = int(line[4:])
                if line.startswith(b"data: "):
                    item = json.loads(line[6:])
                    seen.append(item)
                    assert item["seq"] == current == len(seen)
                    if item["kind"] == "run.waiting_approval":
                        return seen


def events():
    from datetime import datetime
    with isolated() as lab:
        rt = lab.rt
        run = rt.create(human_graph())
        head = disconnect(rt, run)
        n = len(head)
        before = rt.snap(run)
        assert before["run"]["lastSeq"] == n
        rt.end(crash=True)
        rt.start()
        recovered = rt.snap(run)
        assert recovered["pendingApproval"] == before["pendingApproval"]
        resolve(rt, run)
        rt.end(crash=True)
        rt.start()
        final = rt.snap(run)["run"]["lastSeq"]
        path = f"/runs/{run}/events"
        code, meta, stream = rt.raw("GET", path + f"?after={final+1}", headers={"Last-Event-ID": str(n)})
        assert code == 200 and meta["content-type"].startswith("text/event-stream")
        assert meta["x-accel-buffering"] == "no"
        ids = [int(v[4:]) for v in stream.splitlines() if v.startswith(b"id: ")]
        tail = [json.loads(v[6:]) for v in stream.splitlines() if v.startswith(b"data: ")]
        assert [e["seq"] for e in tail] == ids == list(range(n+1, final+1))
        assert tail[-1]["kind"] == "run.succeeded"
        assert rt.raw("GET", path + f"?after={n}")[2] == stream
        assert rt.raw("GET", path + f"?after={final}")[0] == 204
        assert rt.raw("GET", path + f"?after={final+1}")[0] == 409
        rows = scalar(lab, f"""SELECT seq,kind,COALESCE(node_id,''),COALESCE(edge_id,''),at_ms,HEX(payload_json)
             FROM run_events WHERE run_id='{run}' ORDER BY seq""").splitlines()
        assert len(rows) == final
        for row, event in zip(rows, head+tail):
            seq, kind, node, edge, stamp_ms, encoded = row.split("\t")
            assert event["runId"] == run and event["seq"] == int(seq) and event["kind"] == kind
            assert event.get("nodeId", "") == node and event.get("edgeId", "") == edge
            assert event["data"] == json.loads(bytes.fromhex(encoded))
            assert round(datetime.fromisoformat(event["at"].replace("Z", "+00:00")).timestamp()*1000) == int(stamp_ms)
        return dict(cursor=n, first=ids[0], last=final, matched=len(rows), restarts=2, duplicate=0, gaps=0)


def commit_windows():
    with isolated() as lab:
        rt = lab.rt
        lab.agent = lab.new_agent()
        lab.release = lab.register(lab.agent)
        root = Member(rt, enable_team(rt))
        reviewer = root.call("POST", "/team/members", dict(name="质量策略审核", actions=["view", "review"],
                            resources={"agents": [lab.agent]}, active=True), 201)
        path = f"/quality/agents/{lab.agent}/policy"
        actor = reviewer["id"]

        def state():
            return counts(lab, f"SELECT COALESCE(MAX(revision),0) FROM quality_policies WHERE agent_id='{lab.agent}'",
                  f"SELECT COUNT(*) FROM team_audit WHERE member_id='{actor}' AND action='review' AND result=200",
                  f"SELECT COUNT(*) FROM quality_commands WHERE agent_id='{lab.agent}' AND operation_no=8")

        summary = {}
        for stage, mode in [("quality-before-commit", "auto"), ("quality-after-commit", "confirm")]:
            restart(rt, stage)
            member = Member(rt, reviewer["accessKey"])
            version = member.call("GET", path)["revision"]
            assert state() == (version,)*3
            body = dict(expectedRevision=version, sections=dict(repairMode=mode))
            key = {"Idempotency-Key": uid()}
            with ThreadPoolExecutor(1) as pool:
                future = pool.submit(member.call, "PUT", path, body, 200, key)
                wait_at(rt, stage)
                committed = int(stage == "quality-after-commit")
                suspended = state()
                assert suspended == (version+committed,)*3, suspended
                rt.end(crash=True)
                try:
                    future.result()
                except (OSError, http.client.HTTPException):
                    pass
                else:
                    raise AssertionError("客户端在预定中断前已收到回执")
            rt.start()
            member = Member(rt, reviewer["accessKey"])
            assert state() == suspended
            stored = None
            if committed:
                stored = json.loads(bytes.fromhex(scalar(lab, f"""SELECT HEX(JSON_EXTRACT(doc,'$.response'))
                    FROM quality_commands WHERE agent_id='{lab.agent}' AND operation_no=8 ORDER BY store_seq DESC LIMIT 1""")))
            response = member.call("PUT", path, body, 200, key)
            assert response["revision"] == version+1 and response["policy"]["repairMode"] == mode
            if committed:
                assert stored == response
            assert member.call("PUT", path, body, 200, key) == response
            assert member.call("PUT", path, dict(body, sections={}), 409, key)["error"]["code"] == "IDEMPOTENCY_CONFLICT"
            reread = member.call("GET", path)
            assert reread["revision"] == version+1 and reread["policy"]["repairMode"] == mode
            assert state() == (version+1,)*3
            summary[stage] = dict(prior=version, afterCrash=suspended, afterRetry=state(), storedEqualsReturned=True if committed else None)
        return summary


def takeover():
    """A 与 B 是独立进程。只推进本用例的两个租期，数据库时间及其他租户均不受影响。"""
    with isolated() as lab:
        lab.agent = lab.new_agent()
        lab.release = lab.register(lab.agent)
        a = lab.rt
        restart(a, "quality-lease")
        run = lab.turn()["runId"]
        assert lab.wait(run)["request"]["status"] == "succeeded"
        wait_at(a, "quality-lease")
        assert lease_info(lab, run) == ["leased","1","1","1","1","1","1"]
        epoch = int(scalar(lab, "SELECT fence_epoch FROM helm_write_authority WHERE singleton_id=1"))
        # 保留旧 JSON 截止时间。B 必须以数据库的租约列为准。
        scalar(lab, f"""START TRANSACTION;
            UPDATE helm_write_authority SET lease_until_ms=0 WHERE singleton_id=1;
            UPDATE quality_jobs SET lease_until_ms=0 WHERE id='{run}'; COMMIT;""")
        await_value(lambda: "MYSQL_FENCE_LOST" in a.log.read_text(), bool, timeout=9)
        peer = Lab(seed=False, jar=a.dir/"acceptance-service.jar")
        attach(peer.rt, a.dir/"mysql.json")
        with peer:
            await_value(lambda: lease_info(lab, run), lambda row: row[:2] == ["done", "2"], timeout=9)
            assert lease_info(lab, run) == ["done","2","0","0","2","0","0"]
            acquired = int(scalar(lab, "SELECT fence_epoch FROM helm_write_authority WHERE singleton_id=1"))
            assert acquired == epoch+1

            def receipt():
                return scalar(lab, f"""SELECT j.revision,r.revision,
                  JSON_UNQUOTE(JSON_EXTRACT(r.doc,'$.evidenceIndex.digest'))
                  FROM quality_jobs j JOIN quality_requests r ON r.id=j.id WHERE j.id='{run}'""").split()

            stable = receipt()
            assert re.fullmatch("[0-9a-f]+", stable[2])
            assert "QUALITY_LEASE_ACCEPTED" not in a.log.read_text()
            (a.dir / "barrier-resume").touch()
            await_value(lambda: "QUALITY_LEASE_ACCEPTED false" in a.log.read_text(), bool)
            status, denied = a.submit(request_of())
            assert status == 503 and denied["error"]["code"] == "MYSQL_FENCE_LOST", (status, denied.get("error"))
            assert peer.rt.wait(peer.rt.create(request_of()))["run"]["status"] == "succeeded"
            assert receipt() == stable and lease_info(lab, run)[:2] == ["done", "2"]
            return dict(serviceEpochs=[epoch,acquired], workerAttempts=[1,2], lateAccepted=False,
                        oldService=503, evidenceUnchanged=True, newService="succeeded")


class Observed(list):
    """替身收到已派发内容，响应发出前阻塞。"""

    def __init__(self):
        super().__init__()
        self.release = threading.Event()
        self.received = threading.Event()

    def append(self, value):
        super().append(value)
        if "messages" in value and "候选意图" in value["messages"][0].get("content", ""):
            return
        self.received.set()
        self.release.wait(12)


def dispatch(kind):
    from authoring_fixture import AuthoringFixture
    with isolated() as lab:
        observed = Observed()
        tool = None
        try:
            if kind == "api":
                setup_write(lab)
                lab.model.writes = observed
                send = turn_request(lab, "只办一笔")
            elif kind == "mcp":
                tool = AuthoringFixture()
                tool.calls = observed
                server = lab.rt.api("POST", "/mcp/servers", {"name":"故障回环工具", "endpoint":tool.url+"/mcp",
                                   "token":"test-mcp-credential", "tools":[tool.echo]})[1]
                lab.agent = lab.new_agent({"tools": [server["id"]+"/echo"]})
                lab.release = lab.register(lab.agent)
                lab.model.tool = True
                send = turn_request(lab, "调用 echo")
            else:
                assert kind == "llm"
                lab.agent = lab.new_agent()
                lab.release = lab.register(lab.agent)
                lab.model.posts = observed
                send = turn_request(lab, "回答一个问题")
            accepted = send()
            rid = accepted["runId"]
            assert observed.received.wait(9), kind
            before = len(observed)
            row = scalar(lab, f"""SELECT attempt_id,state FROM quality_calls WHERE parent_id='{rid}'
                AND call_type='{kind}' AND state='dispatching'""").split()
            assert len(row) == 2 and row[1] == "dispatching", (kind, row)
            attempt = row[0]
            lab.rt.end(crash=True)
            observed.release.set()
            lab.rt.start()
            assert send() == accepted
            detail = lab.wait(rid)
            calls = [x for x in detail["calls"] if x["attemptId"] == attempt]
            assert len(calls) == 1 and calls[0]["status"] == "unknown" and not calls[0]["reusable"]
            assert calls[0]["delivery"] == "unknown"
            assert len(observed) == before
            assert counts(lab, f"""SELECT COUNT(*) FROM quality_calls WHERE parent_id='{rid}' AND
                      attempt_id='{attempt}' AND state='unknown'""",
                      f"SELECT COUNT(*) FROM quality_requests WHERE id='{rid}'") == (1,1)
            if kind == "api":
                assert detail["request"]["error"]["code"] == "API_OUTCOME_UNKNOWN"
                assert len(lab.model.writes) == 1
            if kind == "mcp":
                assert len(tool.calls) == 1
            intents = sum("候选意图" in v.get("messages", [{}])[0].get("content", "") for v in observed)
            assert before-intents == 1
            return dict(kind=kind, priorIntent=intents, observed=before-intents, resent=0, sameAttempt=True, receipt="unknown",
                        reusable=False, status=detail["request"]["status"])
        finally:
            observed.release.set()
            if tool:
                tool.close()


def http_unknown():
    return dispatch("api")


def mcp_unknown():
    return dispatch("mcp")


def model_unknown():
    return dispatch("llm")


def actors():
    with isolated() as lab:
        api_id = setup_write(lab)
        rt = lab.rt
        links = rt.api("GET","/agents/"+lab.agent)[1]["config"]["flows"]
        flow_ids=[f["workflowId"] for f in links]
        rid = lab.turn("等待人工")["runId"]
        aid = rt.wait(rid, {"waiting_approval"})["pendingApproval"]["approvalId"]
        owner = Member(rt, enable_team(rt))
        path = f"/runs/{rid}/approvals/{aid}/decision"
        users = {}
        for decision in ("approve","reject"):
            config = dict(name="流程处理员 "+decision, actions=["view","debug"],
                          resources={"agents":[lab.agent],"apis":[api_id],"workflows":flow_ids}, active=True)
            created = owner.call("POST", "/team/members", config, 201)
            users[decision] = Member(rt, created["accessKey"])
        assert len({m.principal["id"] for m in users.values()}) == 2

        def decide(decision):
            user = users[decision]
            headers = {"Origin":rt.origin, "Content-Type":"application/json", "Cookie":user.cookie}
            return rt.raw("POST", path, json.dumps(dict(decision=decision)).encode(), headers)[0]

        result = simultaneous(decide, list(users))
        assert sorted(result) == [200,409], result
        snap = await_value(lambda: users["approve"].call("GET", f"/runs/{rid}"),
                           lambda r: r["run"]["status"] in {"succeeded","failed"})
        assert snap["run"]["status"] == ("succeeded" if result[0] == 200 else "failed")
        assert counts(lab, f"SELECT COUNT(*) FROM run_events WHERE run_id='{rid}' AND kind='approval.resolved'",
                      f"SELECT COUNT(*) FROM team_audit WHERE object_id='{path}' AND result=200",
                      f"SELECT COUNT(DISTINCT member_id) FROM team_audit WHERE object_id='{path}'") == (1,1,2)
        return dict(operators=2, decisions=sorted(result), successfulAudits=1, resolvedEvents=1)


def busy_lease():
    """现有写事务跨过锁等待上限，但尚在租期内。只允许持有同一会话锁的实例继续续租。"""
    with isolated() as lab:
        token = scalar(lab,"SELECT CONCAT(owner_id, '/', fence_epoch) FROM helm_write_authority")
        scalar(lab,"START TRANSACTION; SELECT singleton_id FROM helm_write_authority WHERE singleton_id=1 FOR UPDATE; SELECT SLEEP(14); COMMIT;")
        code,head=lab.rt.submit(request_of())
        assert code==202,(code,head)
        assert lab.rt.wait(head["runId"])["run"]["status"]=="succeeded"
        assert scalar(lab,"SELECT CONCAT(owner_id, '/', fence_epoch) FROM helm_write_authority")==token
        return dict(blockSeconds=14, writeAccepted=True, ownerRetained=True)


CASES = {
    "capacity": last_slot, "competition": competition, "actors": actors,
    "events": events, "commit": commit_windows, "http": http_unknown, "model": model_unknown,
    "mcp": mcp_unknown, "lease": takeover, "busy": busy_lease,
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="*", help="默认全跑，可单独指定 " + "、".join(CASES))
    args = parser.parse_args()
    report = {}
    for key in args.cases or CASES:
        if key not in CASES:
            parser.error("未知用例 " + key)
        report[key] = CASES[key]()
        print(f"{key} 通过", flush=True)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()

"""通过回环 HTTP 接口验证双向保留、显式放行、超时提醒和独立后台预算。"""
import argparse
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext

from quality_support import Lab, stamp, uid
from quality_us2 import end, policy
from quality_us4 import until
from quality_us6 import qualified
from quality_us7 import setup_write
from runtime_support import await_value, human_graph, model_graph, request_of


def settings(rt, **limits):
    rt.extra_env.update({"MODEL_UI_RUN_" + key: str(value) for key, value in limits.items()})


def observe(rt):
    code, data = rt.api("GET", "/operations")
    assert code == 200, (code, data)
    counts = data["capacity"]
    assert counts["total"] == counts["online"]["total"] + counts["debug"]["total"]
    for lane in ("debug", "online"):
        group = counts[lane]
        assert group["total"] == group["running"] + group["queued"] + group["suspended"]
        assert group["suspended"] == group["approvals"] + group["breakpoints"]
        assert group["total"] == sum(a["total"] for a in group["agents"])
    return counts


def cancel(rt, rid):
    assert rt.api("POST", "/runs/" + rid + "/cancel", {})[0] == 200


def waiting(rt, rid):
    return rt.wait(rid, {"waiting_approval"})["pendingApproval"]["approvalId"]


def online(lab, message):
    path = f"/agents/{lab.agent}/sessions/{uid()}/turns"
    key = uid()
    body = dict(channel="support", occurredAt=stamp(), message=message, turnId=uid())
    return lambda code=202: lab.call("POST", path, body, code, key=key, source=True)


def rejected(data, lane, reason):
    error = data["error"]
    assert error["code"] == "RUN_CAPACITY" and error["lane"] == lane and error["reason"] == reason, error


def isolation():
    lab = Lab(seed=False)
    rt = lab.rt
    # 显式覆盖新默认配额，以原 34/36 边界核验两类队列隔离。默认隔离另由 phase1_operations 验收。
    settings(rt, WAIT_TIMEOUT_MS=1000, ONLINE_SUSPENDED_LIMIT=34, AGENT_SUSPENDED_LIMIT=34)
    with lab, ThreadPoolExecutor(6) as pool:
        setup_write(lab)
        debug = list(pool.map(lambda _: rt.create(human_graph()), range(33)))
        approvals = list(pool.map(lambda rid: waiting(rt, rid), debug))
        assert observe(rt)["debug"]["approvals"] == 33
        first = online(lab, "等待人工")
        one = first()["runId"]
        waiting(rt, one)
        key = uid()
        last = rt.submit(human_graph(), key)
        assert last[0] == 202
        debug.append(last[1]["runId"])
        waiting(rt, debug[-1])
        assert observe(rt)["debug"]["approvals"] == 34
        # 34 条挂起时再进一条受信的线上请求。断点对外仍为 running，监测单列。
        two = online(lab, "暂停连线")()["runId"]
        breakpoint = await_value(lambda: rt.snap(two)["pendingBreakpoint"], bool)
        rejected(rt.submit(request_of())[1], "debug", "lane_limit")
        third = online(lab, "受理重试")
        rejected(third(429), "online", "total_limit")
        assert first()["runId"] == one
        repeated = rt.submit(human_graph(), key)
        assert repeated[0] == 200 and repeated[1]["runId"] == debug[-1]
        assert rt.submit(request_of(), key)[0] == 409
        counts = await_value(lambda: observe(rt), lambda c: c["online"]["overdue"] == 2)
        assert counts["total"] == 36 and counts["limits"]["total"] == 36
        assert counts["online"]["oldestWaitingMs"] >= 1000 and counts["debug"]["overdue"] == 34
        assert counts["online"]["agents"] == [dict(agentId=lab.agent, total=2, approvals=1,
                                                breakpoints=1, queued=0, running=0, overdue=2)]
        assert counts["online"]["lastRejected"]["agentId"] == lab.agent
        assert counts["online"]["rejectionReasons"] == {"total_limit": 1}
        assert counts["debug"]["rejectionReasons"] == {"lane_limit": 1}
        assert counts["online"]["running"] == 0 and counts["debug"]["running"] == 0
        await_value(lambda: rt.log.read_text().count("RUN_WAIT_OVERDUE "), lambda n: n == 36)
        calls = len(lab.model.posts)
        rt.end(crash=True)
        rt.start()
        assert len(lab.model.posts) == calls
        restored = observe(rt)
        assert restored["online"]["overdue"] == 2 and restored["debug"]["approvals"] == 34
        assert restored["debug"]["rejected"] == 0
        assert rt.snap(two)["pendingBreakpoint"] == breakpoint
        assert waiting(rt, debug[0]) == approvals[0]
        path = f"/runs/{two}/breakpoints/{breakpoint['edgeId']}/release"
        assert list(pool.map(lambda _: rt.api("POST", path, {})[0], range(3))) == [200] * 3
        assert rt.wait(two)["run"]["status"] == "succeeded"
        retry = third()["runId"]
        assert rt.wait(retry)["run"]["status"] == "succeeded"
        assert third()["runId"] == retry
        assert rt.decide(debug[0], approvals[0], "reject")[0] == 200
        assert rt.wait(debug[0])["error"]["code"] == "APPROVAL_REJECTED"
        list(pool.map(lambda rid: cancel(rt, rid), debug[1:]))
        # 反方向亦能受理。先保留线上首条，再补满其余 33 条。
        live = [one] + list(pool.map(lambda _: online(lab, "等待人工")()["runId"], range(33)))
        list(pool.map(lambda rid: waiting(rt, rid), live))
        rejected(online(lab, "线上超额")(429), "online", "lane_limit")
        assert rt.wait(rt.create(request_of()))["run"]["status"] == "succeeded"
        results = list(pool.map(lambda _: rt.submit(human_graph()), range(6)))
        assert sorted(status for status, _ in results) == [202, 202, 429, 429, 429, 429]
        for status, receipt in results:
            if status == 429:
                rejected(receipt, "debug", "total_limit")
            else:
                waiting(rt, receipt["runId"])
        full = observe(rt)
        assert full["total"] == 36 and full["online"]["approvals"] == 34 and full["debug"]["approvals"] == 2
        assert full["debug"]["queueMs"]["count"] >= 3 and full["debug"]["executionMs"]["count"] >= 3
        assert not lab.model.writes
        return dict(debugWaiting=34, onlineWaiting=34, total=36, overdue=36, restored=36,
                    concurrentDebugAccepted=2, concurrentDebugRejected=4, retry=True, duplicateDispatch=0)


def limits():
    lab = Lab(seed=False)
    rt = lab.rt
    settings(rt, LANE_LIMIT=5, TOTAL_LIMIT=7, ACTIVE_LIMIT=2, SUSPENDED_LIMIT=1,
             ONLINE_WORKERS=1, DEBUG_WORKERS=1, ONLINE_BRANCHES=1, DEBUG_BRANCHES=1)
    with lab:
        setup_write(lab)
        pending = rt.create(human_graph())
        approval = waiting(rt, pending)
        case = request_of()
        case["graph"]["edges"][0]["breakpoint"] = {"mode": "always"}
        rejected(rt.submit(case)[1], "debug", "suspended_limit")
        assert rt.wait(rt.create(request_of()))["run"]["status"] == "succeeded"
        hold = threading.Event()
        started = threading.Event()

        def slow(_):
            started.set()
            hold.wait(20)
            return "收到"

        lab.model.answers["请回答"] = slow
        try:
            active = rt.create(model_graph(provider="deepseek", model="deepseek-v4-pro"))
            assert started.wait(5), "调试模型替身没有收到请求"
            older = rt.create(request_of())
            rejected(rt.submit(request_of())[1], "debug", "active_limit")
            assert rt.decide(pending, approval, "approve")[0] == 200
            assert rt.decide(pending, approval, "approve")[0] == 200
            live = online(lab, "等待人工")()["runId"]
            waiting(rt, live)
            state = observe(rt)
            assert state["debug"]["queued"] == 2 and state["debug"]["running"] == 1
            assert state["debug"]["oldestQueuedMs"] > 0 and state["online"]["approvals"] == 1
            rejected(online(lab, "暂停连线")(429), "online", "suspended_limit")
        finally:
            hold.set()
        assert all(rt.wait(r)["run"]["status"] == "succeeded" for r in (active, older, pending))
        assert rt.decide(pending, approval, "approve")[0] == 200
        assert rt.decide(pending, approval, "reject")[0] == 409

        def last_started(run):
            events = rt.api("GET", f"/runs/{run}/timeline?limit=100")[1]["items"]
            return [e["at"] for e in events if e["kind"] == "run.started"]

        assert len(last_started(pending)) == 2
        assert last_started(older)[0] <= last_started(pending)[1]
        paused = rt.create(case)
        await_value(lambda: rt.snap(paused)["pendingBreakpoint"], bool)
        rejected(rt.submit(human_graph())[1], "debug", "suspended_limit")
        cancel(rt, paused)
        cancel(rt, live)
        assert rt.api("POST", f"/runs/{paused}/breakpoints/e1/release", {})[0] == 409
        assert observe(rt)["debug"]["queueMs"]["max"] > 0
        return dict(active=2, suspended=1, restoredWhileFull=True, duplicateDecisions=0, bypass=0)


def mixed():
    """同一个 Agent 的两类任务各占满一次单线程和分支池，验证另一类仍能完成。"""
    lab = Lab()
    rt = lab.rt
    settings(rt, ONLINE_WORKERS=1, DEBUG_WORKERS=1, ONLINE_BRANCHES=1, DEBUG_BRANCHES=1)
    with lab:
        def debug():
            root = f"/agents/{lab.agent}/sessions"
            sid = uid()
            assert rt.api("POST", root, {"id": sid})[0] == 201
            status, receipt = rt.api("POST", root + "/" + sid + "/turns", {"id": uid(), "message": "调试运行"})
            assert status == 202, receipt
            return receipt["runId"]

        def live():
            return online(lab, "线上运行")()["runId"]

        for lane, held, independent in (("online", live, debug), ("debug", debug, live)):
            started, release = threading.Event(), threading.Event()

            def block_first(_):
                if not started.is_set():
                    started.set()
                    release.wait(20)
                return {"intent": "other"}

            lab.model.answers["候选意图"] = block_first
            try:
                active = held()
                assert started.wait(6)
                queued = held()
                assert rt.wait(independent())["run"]["status"] == "succeeded"
                state = observe(rt)[lane]
                assert state["queued"] == state["running"] == 1 and state["agents"][0]["agentId"] == lab.agent
                assert rt.snap(queued)["run"]["status"] == "queued"
            finally:
                release.set()
            assert rt.wait(active)["run"]["status"] == rt.wait(queued)["run"]["status"] == "succeeded"
        return dict(saturatedInBothDirections=True, onlineWorkers=1, debugWorkers=1, branchesPerLane=1)


def background():
    with Lab() as lab:
        rt = lab.rt
        original = qualified(lab)
        policy(lab, repairMode="confirm", inspection={"idleSec": 900, "sampleBps": 10000})
        rt.end()
        settings(rt, REVIEW_WORKERS=0, REPLAY_WORKERS=0)
        rt.start()
        tasks = []
        for index in range(3):
            turn = lab.turn("独立深检 " + str(index))
            assert rt.wait(turn["runId"])["run"]["status"] == "succeeded"
            inspection = lab.call("POST", end(lab, turn), dict(eventId=uid(), lastTurnId=turn["turnId"]), source=True)
            batch = lab.call("POST", f"/agents/{lab.agent}/replays", dict(candidateId=original["candidateId"],
                baselineReleaseId=lab.release, targetStandardVersion=original["standardVersion"],
                cases=[{"runId": original["runId"]}], selectedNodes=[{"nodePath": ["answer"]}]))
            tasks.append(("/inspections/" + inspection["inspectionId"], "/replays/" + batch["batchId"]))
        queued = observe(rt)["background"]
        for lane in ("review", "replay"):
            assert queued[lane]["queued"] == 3 and queued[lane]["running"] == 0, queued
        rt.end(crash=True)
        settings(rt, REVIEW_WORKERS=2, REPLAY_WORKERS=2)
        resume = threading.Event()
        reviews, replays = [], []
        score = lab.model.answers["回归评测"]

        def hold(calls, result):
            def wait_for_release(request):
                calls.append(request)
                resume.wait(20)
                return result
            return wait_for_release

        lab.model.answers["会话深检"] = hold(reviews, {"findings": []})
        lab.model.answers["回归评测"] = hold(replays, score)
        try:
            rt.start()
            await_value(lambda: (len(reviews), len(replays)), lambda v: v == (2, 2))
            busy = observe(rt)["background"]
            for lane in ("review", "replay"):
                assert busy[lane]["queued"] == 1 and busy[lane]["running"] == 2, busy
            # 两个深检和两组回归都占满预算时，调试和在线仍分别推进。
            assert rt.wait(rt.create(request_of()))["run"]["status"] == "succeeded"
            assert lab.wait(lab.turn("在线优先")["runId"])["request"]["status"] == "succeeded"
            assert len(reviews) == len(replays) == 2
        finally:
            resume.set()
        gates = set()
        for inspection, replay in tasks:
            assert until(lab, inspection, {"completed"})["deepCount"] == 1
            result = until(lab, replay, {"completed"})
            assert result["completedCount"] == 1
            gates.add(result["gateId"])
        assert len(gates) == 3 and len(reviews) == 3 and len(replays) == 6, (len(gates), len(reviews), len(replays))
        final = observe(rt)["background"]
        assert final["review"]["total"] == final["replay"]["total"] == 0
        return dict(budget=2, restoredReviews=3, restoredReplays=3, sideScores=6, distinctGates=3)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysql", action="store_true", help="仅启用 mysql_support 的专用临时容器")
    cases = {"isolation": isolation, "limits": limits, "mixed": mixed, "background": background}
    parser.add_argument("cases", nargs="*", help="可选独立用例 " + "、".join(cases))
    args = parser.parse_args()
    context = nullcontext()
    if args.mysql:
        from mysql_support import temporary_mysql
        context = temporary_mysql()
    with context:
        for name in args.cases or cases:
            if name not in cases:
                parser.error("未知用例 " + name)
            print(json.dumps({name: cases[name]()}, ensure_ascii=False), flush=True)

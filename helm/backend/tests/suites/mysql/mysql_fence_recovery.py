"""隔离 MySQL 8.4 写权验收。仅使用 mysql_support 在临时容器创建的库和本地 HTTP 替身。"""
from concurrent.futures import ThreadPoolExecutor
import argparse
import json
import time

from tests.support.mysql.concurrency import Observed, counts, isolated, restart, scalar, turn_request, wait_at
from tests.support.mysql_support import attach, job
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.experiments import setup_write
from tests.support.runtime_support import await_value, request_of


CLOCK = "CAST(UNIX_TIMESTAMP(CURRENT_TIMESTAMP(3))*1000 AS UNSIGNED)"
LOCK = "CONCAT('helm:',LEFT(SHA2(DATABASE(),256),48))"


def status(rt):
    code, result = rt.api("GET", "/operations")
    assert code == 200, (code, result.get("error"))
    state = result["database"]
    assert state["engine"] == "mysql"
    return state


def wait_state(rt, matches):
    """按状态等待，两次运维汇总之间留出时间，避免轮询本身影响写闸测量。"""
    end = time.monotonic()+12
    while True:
        state = status(rt)
        if matches(state):
            return state
        if time.monotonic() >= end:
            raise AssertionError(("等待写权状态超时", state["writer"], state["recovery"]))
        time.sleep(.2)


def lost(rt):
    await_value(lambda: "MYSQL_FENCE_LOST" in rt.log.read_text(), bool, timeout=12)
    code, health = rt.api("GET", "/health")
    assert code == 503 and health["code"] == "MYSQL_FENCE_LOST" and not health["writeReady"]
    code, result = rt.submit(request_of())
    assert code == 503 and result["error"]["code"] == "MYSQL_FENCE_LOST"
    state = status(rt)
    assert state["writer"] == "lost" and state["lostMs"] > 0
    return state


def busy():
    """持锁 14 秒跨过一次 8 秒行锁超时，原连接在租约内仍可续期。"""
    with isolated(MODEL_UI_FENCE_ACTION="restart") as lab:
        rt = lab.rt
        before = status(rt)
        marker = "SELECT owner_id,fence_epoch,IS_USED_LOCK(" + LOCK + ") FROM helm_write_authority"
        old = scalar(lab, marker)
        scalar(lab, """START TRANSACTION;
            SELECT singleton_id FROM helm_write_authority WHERE singleton_id=1 FOR UPDATE;
            SELECT SLEEP(14); COMMIT;""")
        after = wait_state(rt, lambda r: r["lastRenewMs"] > before["lastRenewMs"])
        assert after["lockTimeouts"] > before["lockTimeouts"]
        assert after["writer"] == "serving" and after["onLoss"] == "restart"
        assert scalar(lab, marker) == old and "MYSQL_FENCE_LOST" not in rt.log.read_text()
        assert rt.wait(rt.create(request_of()))["run"]["status"] == "succeeded"
        return dict(blockSeconds=14, lockTimeouts=after["lockTimeouts"], renewed=True, sameOwner=True)


def uncommitted():
    """写事务已做出业务修改，但探针释放时租约已过期，必须连同幂等记录全部回滚。"""
    with isolated() as lab:
        rt = lab.rt
        lab.agent = lab.new_agent()
        path = f"/agents/{lab.agent}/policy"
        restart(rt, "quality-before-commit")
        rev = lab.call("GET", path)["revision"]
        body = dict(expectedRevision=rev, sections=dict(repairMode="auto"))
        key = uid()

        def state():
            return counts(lab,
                          f"SELECT COALESCE(MAX(revision),0) FROM quality_policies WHERE agent_id='{lab.agent}'",
                          f"SELECT COUNT(*) FROM quality_commands WHERE agent_id='{lab.agent}' AND operation_no=8")

        before = state()
        assert before == (rev, 0)
        # 只缩短本用例的租约。等待数据库时钟越过截止点，不改主机或容器时钟。
        scalar(lab, f"UPDATE helm_write_authority SET lease_until_ms={CLOCK}+2200 WHERE singleton_id=1")
        with ThreadPoolExecutor(1) as pool:
            reply = pool.submit(lab.call, "PUT", path, body, 503, key)
            try:
                wait_at(rt, "quality-before-commit")
                await_value(lambda: scalar(lab, f"SELECT lease_until_ms <= {CLOCK} FROM helm_write_authority"),
                            lambda s: s == "1", timeout=6)
            finally:
                (rt.dir/"barrier-resume").touch()
            assert reply.result()["error"]["code"] == "MYSQL_FENCE_LOST"
        assert state() == before
        old = lost(rt)
        assert old["recovery"] == "manual"
        restart(rt)
        first = lab.call("PUT", path, body, key=key)
        assert lab.call("PUT", path, body, key=key) == first
        assert state() == (rev+1, 1)
        return dict(expiredCommit=503, rolledBack=True, mode="manual", writesAfterRetry=1)


def guards():
    """主动停写、临时占用、下一代接管都不能触发旧进程自启或恢复接单。"""
    with isolated(MODEL_UI_FENCE_ACTION="restart") as lab:
        rt = lab.rt
        cfg = rt.dir/"mysql.json"
        start = status(rt)

        def until(target):
            snapshot = wait_state(rt, lambda s: s["recovery"] == target)
            assert snapshot["writer"] == "lost" and snapshot["epoch"] == start["epoch"]
            assert rt.process.poll() is None and "MYSQL_FENCE_RESTART" not in rt.log.read_text()

        # 先让另一会话等待旧写入者断开，旧进程应识别数据库已被占用。
        with ThreadPoolExecutor(1) as pool:
            holder = pool.submit(scalar, lab, f"""
                SELECT GET_LOCK({LOCK},15);
                SELECT SLEEP(5);
                SELECT RELEASE_LOCK({LOCK});""")
            scalar(lab, "UPDATE helm_write_authority SET lease_until_ms=0 WHERE singleton_id=1")
            lost(rt)
            until("occupied")
            assert holder.result().split() == ["1", "0", "1"]
        # 真正的 freeze 会同时推进代次并清理 owner，应先显示停写，而非已接管。
        assert job(cfg, "freeze")[-1]["mode"] == "frozen"
        until("maintenance")
        job(cfg, "activate")
        peer = Lab(seed=False, jar=rt.dir/"acceptance-service.jar")
        attach(peer.rt, cfg)
        with peer:
            until("superseded")
            assert lost(rt)["recovery"] == "superseded"
            assert status(peer.rt)["epoch"] > start["epoch"]
            assert peer.rt.wait(peer.rt.create(request_of()))["run"]["status"] == "succeeded"
            assert counts(lab, "SELECT COUNT(*) FROM runs") == (1,)
        return dict(guards=["occupied", "maintenance", "superseded"], oldWrite=503, peerWrite=202)


def restart_unknown():
    """真实回环接口已接收请求，此时失去写权。新进程只能保留未知回执，不能再次发送。"""
    with isolated(MODEL_UI_FENCE_ACTION="restart") as lab:
        rt = lab.rt
        setup_write(lab)
        probe = Observed()
        lab.model.writes = probe
        send = turn_request(lab, "只办一笔")
        before = status(rt)
        assert before["onLoss"] == "restart" and before["writer"] == "serving"
        accepted = send()
        rid = accepted["runId"]
        try:
            assert probe.received.wait(10)
            lookup = f"SELECT attempt_id,state FROM quality_calls WHERE parent_id='{rid}' AND call_type='api'"
            attempt, state = scalar(lab, lookup).split()
            assert state == "dispatching" and len(probe) == 1
            begin = time.monotonic()
            scalar(lab, "UPDATE helm_write_authority SET lease_until_ms=0 WHERE singleton_id=1")
            assert lost(rt)["epoch"] == before["epoch"]
            detected = time.monotonic()
        finally:
            probe.release.set()
        exit_code = rt.process.wait(timeout=45)
        assert exit_code == 75 and "MYSQL_FENCE_RESTART" in rt.log.read_text()
        assert scalar(lab, f"SELECT IS_FREE_LOCK({LOCK})") == "1"
        assert scalar(lab, lookup).split() == [attempt, "dispatching"]
        rt.start()
        ready = time.monotonic()
        after = status(rt)
        assert after["writer"] == "serving" and after["epoch"] == before["epoch"]+1
        assert send() == accepted
        detail = lab.wait(rid)
        calls = [m for m in detail["calls"] if m["attemptId"] == attempt]
        assert len(calls) == 1 and not calls[0]["reusable"]
        assert calls[0]["status"] == calls[0]["delivery"] == "unknown"
        assert detail["request"]["error"]["code"] == "API_OUTCOME_UNKNOWN"
        assert scalar(lab, lookup).split() == [attempt, "unknown"]
        assert rt.api("GET", f"/request-logs/{rid}")[0] == 200
        assert counts(lab, "SELECT COUNT(*) FROM quality_requests", "SELECT COUNT(*) FROM runs") == (1, 1)
        assert rt.wait(rt.create(request_of()))["run"]["status"] == "succeeded"
        assert len(probe) == 1
        return dict(exitCode=exit_code, oldWrite=503, newWrite=202, sameRequest=True,
                    dispatched=1, resent=0, receipt="unknown", epochs=[before["epoch"], after["epoch"]],
                    detectionMs=round((detected-begin)*1000), readyMs=round((ready-begin)*1000))


CASES = dict(busy=busy, transaction=uncommitted, guards=guards, restart=restart_unknown)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("cases", nargs="*", help="默认全跑，可指定 " + "、".join(CASES))
    report = {}
    for item in cli.parse_args().cases or CASES:
        if item not in CASES:
            cli.error("未知用例 " + item)
        report[item] = CASES[item]()
        print(item, "通过", flush=True)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))

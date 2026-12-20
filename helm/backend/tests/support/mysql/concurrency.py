"""临时 MySQL 的并发检查、重启控制与服务端观察。"""
import json
import threading
from tests.support.identity import stamp, uid
from tests.support.quality.quality_support import Lab
from tests.support.runtime_support import await_value
from tests.support.mysql_support import dbsql, enable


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

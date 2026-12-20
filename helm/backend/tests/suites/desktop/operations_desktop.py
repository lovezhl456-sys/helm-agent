"""只用隔离工作区，确认待审批、线上受理、队列统计、错误状态和日志跳转。"""
from tests.paths import BROWSER
from http.server import ThreadingHTTPServer
from pathlib import Path
import json
import subprocess
import threading
from tests.support.desktop.quality_browser_fixture import Hub
from tests.support.quality.quality_support import Lab
from tests.support.runtime_support import human_graph
from tests.support.execution.capacity import settings, waiting
from tests.support.runtime_support import await_value


def run():
    lab=Lab()
    settings(lab.rt, WAIT_TIMEOUT_MS=1000)
    with lab, ThreadingHTTPServer(("127.0.0.1",0),Hub) as server:
        rt=lab.rt
        rid=rt.create(human_graph())
        waiting(rt,rid)
        online=lab.turn("查询订单 0042")
        lab.wait(online["runId"])
        snap=await_value(lambda:rt.api("GET","/operations")[1],
                         lambda data:data["capacity"]["debug"]["overdue"]==1)
        assert snap["lastDay"]["onlineAccepted"]==1 and snap["lastDay"]["accepted"]==2,snap["lastDay"]
        assert snap["lastDay"]["business"]==0 and snap["lastDay"]["acceptance"]==1
        assert snap["lastDay"]["exposures"]==0 and snap["dependencies"]["inputSources"]==1
        assert snap["capacity"]["debug"]["overdueRuns"][0]["runId"]==rid
        assert snap["capacity"]["online"]["executionMs"]["count"]>=1
        assert snap["retrieval"]["starts"]==0
        assert lab.key not in json.dumps(snap) and "查询订单 0042" not in json.dumps(snap,ensure_ascii=False)
        base=f"http://127.0.0.1:{server.server_port}"
        server.rt=rt
        server.meta=dict(origin=base,runId=rid,fixture="helm-ops-016")
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            subprocess.run(["node","desktop/browser_operations.cjs",base],cwd=BROWSER,check=True,timeout=140)
            assert rt.api("GET","/operations")[1]["capacity"]["debug"]["approvals"]==1
        finally:
            server.shutdown()
            worker.join(5)


if __name__=="__main__":
    run()

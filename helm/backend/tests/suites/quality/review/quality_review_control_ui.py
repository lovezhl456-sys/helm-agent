"""R01、R02、R10。浏览器操作真实隔离服务，仅在一次性实验上走审批。"""
from tests.paths import BROWSER
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import threading

from tests.support.desktop.quality_browser_fixture import Hub
from tests.support.quality.quality_support import Lab
from tests.support.quality.experiments import create


def run():
    with Lab() as lab, ThreadingHTTPServer(("127.0.0.1", 0), Hub) as server:
        assert lab.rt.port not in (8080, 8794) and server.server_port not in (8080, 8794)
        experiment, _ = create(lab, "user_hash", [{"targetBps": 100}])
        server.rt = lab.rt
        origin = f"http://127.0.0.1:{server.server_port}"
        server.meta = dict(fixture="model-ui-review-control", origin=origin,
                           agentId=lab.agent, experimentId=experiment)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            subprocess.run(["node", "quality/browser_quality_review_control.cjs", origin],
                           cwd=BROWSER, check=True, timeout=90)
        finally:
            server.shutdown()
            worker.join(5)
        rules = lab.call("GET", f"/agents/{lab.agent}/policy")["policy"]["riskRules"]
        assert len(rules) == 1
        rule = rules[0]
        assert (rule["itemId"], rule["evidenceType"], rule["action"]) == ("refund", "model", "rollback")
        assert rule["condition"]["keyword"] == "特殊词" and rule["condition"]["minCount"] == 12
        final = lab.call("GET", "/experiments/" + experiment)
        assert final["status"] == "stopped" and final["activeBps"] == 0
        assert final["closure"]["previousBps"] == 100 and len(final["approvals"]) == 1
        assert [s["targetBps"] for s in final["stages"]] == [100, 2000]
        return dict(keywordThreshold=12, approvedBps=100, appendedBps=2000, stoppedBps=0, tableIdentity=True)


if __name__ == "__main__":
    print(json.dumps(run()))

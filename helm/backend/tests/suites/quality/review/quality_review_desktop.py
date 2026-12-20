"""R13–R16。只在 Lab 临时库和回环站点运行，验证真实页面与 Java 后端的交互。"""
from tests.paths import BROWSER
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import threading
from urllib.parse import quote

from tests.support.desktop.quality_browser_fixture import Hub
from tests.support.quality.quality_support import Lab
from tests.support.quality.standards import policy
from tests.support.quality.admission import qualified
from tests.support.runtime_support import await_value


class ReviewHub(Hub):
    def send_bytes(self, status, raw, kind="application/json"):
        if self.command == "POST" and self.path.endswith("/standards/drafts") and status == 202:
            # 服务端已经落库。每种异常只破坏首次回执，保留重试时的正常响应。
            requests = self.server.accepted
            requests.append((self.headers["Idempotency-Key"], json.loads(raw)["draftId"]))
            if len(requests) == 1:
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw[:15])
                self.wfile.flush()
                self.close_connection = True
                return
            if len(requests) == 3:
                return super().send_bytes(status, b'{not-json', kind)
        super().send_bytes(status, raw, kind)


def prepare_batches(lab):
    candidate = qualified(lab)
    policy(lab, gates=[{"itemId": "refund", "mode": "must"}])

    def score(request):
        prompt = json.loads(request["messages"][-1]["content"])
        status = "fail" if prompt["input"] == "末页失败样本" else "pass"
        return {"scores": [{"itemId": "refund", "status": status, "reason": "分页核对"}]}

    lab.model.answers["回归评测"] = score
    cases = [{"runId": candidate["runId"]}]
    for i in range(1, 61):
        turn = lab.turn("末页失败样本" if i == 60 else f"退款进度 {i}")
        assert lab.wait(turn["runId"])["request"]["status"] == "succeeded"
        cases.append({"runId": turn["runId"]})

    batches = []
    for count in (30, 31, 61):
        selected = cases[:count - 1] + [cases[-1]]
        result = lab.call("POST", f"/agents/{lab.agent}/replays", {
            "candidateId": candidate["candidateId"], "baselineReleaseId": lab.release,
            "targetStandardVersion": candidate["standardVersion"], "selectedNodes": ["answer"],
            "cases": selected,
        })
        path = "/replays/" + result["batchId"]
        page = await_value(lambda: lab.call("GET", path),
                           lambda row: row["status"] in ("completed", "failed"), timeout=100)
        assert page["status"] == "completed", page.get("error")
        assert page["acceptedCount"] == page["completedCount"] == count
        gate = lab.call("GET", "/gates/" + page["gateId"])
        assert gate["decision"] == "blocked" and len(gate["blockingCases"]) == 1, gate["checks"]
        case_ids = [row["caseId"] for row in page["cases"]]
        while page.get("nextCursor"):
            page = lab.call("GET", path + "?cursor=" + quote(page["nextCursor"], safe=""))
            case_ids.extend(row["caseId"] for row in page["cases"])
        assert len(set(case_ids)) == count
        assert gate["blockingCases"][0]["caseId"] == case_ids[-1]
        batches.append({"batchId": result["batchId"], "cases": case_ids})
    return batches


def run():
    with Lab() as lab, ThreadingHTTPServer(("127.0.0.1", 0), ReviewHub) as server:
        assert lab.rt.port not in (8080, 8794) and server.server_port not in (8080, 8794)
        batches = prepare_batches(lab)
        status, library = lab.rt.api("POST", "/knowledge-bases", {"name": "桌面草稿测试"})
        assert status == 201
        lab.model.answers["评测标准草稿"] = {"items": [
            {"itemId": "refund", "title": "退款核对", "judge": "按订单状态核验", "evidence": ["订单"]}
        ]}
        server.rt = lab.rt
        server.accepted = []
        origin = "http://127.0.0.1:" + str(server.server_port)
        server.meta = {"fixture": "model-ui-review-desktop", "agentId": lab.agent,
                       "origin": origin, "libraryId": library["id"], "batches": batches}
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            subprocess.run(["node", "quality/browser_quality_review_desktop.cjs", origin],
                           cwd=BROWSER, check=True, timeout=150)
        finally:
            server.shutdown()
            worker.join(timeout=5)
        saved = server.accepted
        assert len(saved) == 6 and saved[::2] == saved[1::2], saved
        assert len({item[1] for item in saved}) == 3
        drafts = await_value(lambda: lab.call("GET", f"/agents/{lab.agent}/policy")["drafts"],
                             lambda ds: len(ds) == 3 and all(d["status"] == "draft" for d in ds))
        calls = sum("评测标准草稿" in p["messages"][0]["content"] for p in lab.model.posts)
        assert calls == len(drafts) == 3
        return {"draftRequests": len(saved), "drafts": len(drafts), "modelDraftCalls": calls,
                "replayCases": [len(b["cases"]) for b in batches], "agentDraft": True, "chatDraft": True}


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False))

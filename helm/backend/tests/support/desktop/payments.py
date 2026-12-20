"""支付状态回环服务及冻结实验的核验操作。"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
from urllib.parse import parse_qs, urlencode, urlsplit
from tests.support.runtime_support import ROOT


class Payments:
    """报价、支付和退款是不同事实。这个接收器只提供查单支付回执，记录任何写尝试。"""
    def __init__(self):
        outer = self
        self.reads, self.writes = [], []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                url = urlsplit(self.path)
                if url.path in ("/practice/model-ui/examples/orders/A1024.json",
                                "/practice/model-ui/examples/orders/B2048.json"):
                    # 待审批的旧候选独立使用另一笔合成订单，不得混入 A1024 的检索结果。
                    selected="A1024" if url.path.endswith("A1024.json") else "B2048"
                    outer.reads.append(selected)
                    raw=((ROOT.parent/"frontend/examples/orders/A1024.json").read_bytes() if selected=="A1024"
                         else json.dumps({"orderId":"B2048","status":"paid"}).encode())
                    self.send_response(200)
                    self.send_header("Content-Type","application/json")
                    self.send_header("Content-Length",str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                order = parse_qs(url.query).get("orderId", [""])[0]
                if url.path != "/payments" or order not in ("A1024", "B2048"):
                    return self.send_error(400)
                outer.reads.append(order)
                result = {"orderId": order, "paymentState": "支付成功", "operationId": "PAY-" + order}
                raw = json.dumps(result, ensure_ascii=False).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                outer.writes.append(self.path)
                self.send_error(405)

            do_PUT = do_PATCH = do_DELETE = do_POST

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:" + str(self.server.server_port)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def frozen(lab, meta):
    url="/experiments/"+meta["experimentId"]
    exp=lab.call("GET",url)
    status=lab.call("GET","/experiments?"+urlencode(dict(agentId=lab.agent,overview=1)))
    assert status["stableReleaseId"]==meta["releaseId"]
    assert exp["activeBps"]==0 and exp["pendingApproval"]["targetBps"]==100
    assert exp["pendingApproval"]["approvalId"]==meta["approvalId"] and exp["pendingApproval"]["status"]=="pending"
    assert exp["candidateId"]==meta["oldCandidateId"] and exp["gateId"]==meta["oldGateId"]
    assert status["occupying"]["candidateId"]==meta["oldCandidateId"] and status["occupying"]["exposureTotal"]==0
    if meta.get("candidateId"):
        assert status["latestPassed"]["candidateId"]==meta["candidateId"]
    return exp["revision"]

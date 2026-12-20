"""售后订单矩阵和查询回环服务，记录实际调用次数。"""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time
from tests.support.agent_workspace import graph
from tests.support.release.stages import must_gate, trial
from tests.support.identity import uid
from tests.support.quality.standards import policy
from tests.support.quality.repairs import CHANGES


# 每组用不同订单重复相同的业务场景。重复退款是接口明确返回的业务异常，和同一事件重报分开核验。
SCENES = ("paid", "credited", "duplicate_refund", "accepted", "timeout")
MAPPED = {"credited": "succeeded", "duplicate_refund": "failed", "accepted": "pending"}
ORDERS = {prefix+str(6101+i): scene for prefix in ("D", "E") for i, scene in enumerate(SCENES)}
ORDERS.update(F7101="paid", F7102="credited")
FIXTURE_ANSWERS = {
    "paid": "只查询到支付记录，无法确认退款到账。请提供退款申请编号。",
    "credited": "收到退款到账回执。",
    "duplicate_refund": "回执提示重复退款，请联系专员核对。",
    "accepted": "退款申请已受理，仍需核对到账状态。",
}


def answer(request):
    # 替身按本轮实际业务输出回显，核对后端送入和取回的内容。答复本身不做模型质量证据。
    prompt = request["messages"][-1]["content"]
    return next((text for kind, text in FIXTURE_ANSWERS.items() if "查询状态 "+kind in prompt), "请提供订单号。")


@contextmanager
def orders():
    reads = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            order = self.path.removeprefix("/refund/")
            reads.append(order)
            if order not in ORDERS:
                self.send_error(404)
                return
            kind = ORDERS[order]
            if kind == "timeout":
                # 晚到的成功响应不能成为本轮已确认的退款结果。
                time.sleep(1.5)
                kind = "credited"
            payload = dict(order=order, status=kind)
            if kind == "paid":
                payload["paymentId"] = "PAY-"+order
            else:
                payload["operationId"] = "RF-"+order
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield "http://127.0.0.1:%d/refund/{order}" % server.server_port, reads
        finally:
            server.shutdown()
            worker.join(timeout=3)


def provision(lab, url):
    def add(path, payload):
        code, data = lab.rt.api("POST", path, payload, uid())
        assert code == 201, (path, code, data.get("error"))
        return data["id"]

    definition = dict(name="隔离退款查单", method="GET", url=url, timeoutMs=600, auth={"mode":"none"},
                      inputs=[{"name":"order", "in":"path", "target":"order", "type":"string"}],
                      outputs=[dict(name="state", type="string", path="status"),
                               dict(name="operationId", type="string", path="operationId", required=False)])
    api = add("/http-apis", dict(id=uid(), definition=definition))
    flow = graph("售后查单", "查询状态 {{apiResult.state}}")
    flow["nodes"] += [
        dict(id="extract", type="text", name="本轮订单", x=120, y=10,
             config=dict(operation="orderId", source="{{question}}")),
        dict(id="lookup", type="api", name="退款查单", x=360, y=10,
             config=dict(apiId=api, bindings=dict(order=dict(source="variable", path="text"))))]
    flow["edges"] = [{"id":a+"_"+b, "from":a, "to":b, "port":"next"} for a, b in
                     [("in", "extract"), ("extract", "lookup"), ("lookup", "out")]]
    workflow = add("/workflows", dict(graph=flow))
    route = dict(workflowId=workflow, intent="refund_status", priority=10, description="查询指定订单的退款进度")
    lab.agent = lab.new_agent(dict(name="隔离售后对照", flows=[route]))
    lab.release = lab.register(lab.agent)
    lab.model.intent = "refund_status"
    lab.model.answers["根据退款实际状态"] = answer
    lab.model.answers[CHANGES[1]["after"]] = answer
    policy(lab, outcomeMappings=[dict(actionType="refund", targetId=api, operationIdPath="operationId",
           statusPath="response.status", allowedSources=["node", "callback"], statusMap=MAPPED)])
    gate = must_gate(lab)
    exp, stage = trial(lab, gate, [dict(metricId="successRate", sampleUnit="user"),
                                   dict(metricId="businessSuccessRate", sampleUnit="operation", actionType="refund")])
    trial_info = lab.call("GET", "/experiments/"+exp)
    assert trial_info["activeBps"] == 100 and trial_info["routingMode"] == "user_hash"
    status, operations = lab.rt.api("GET", "/operations")
    assert status == 200 and operations["dependencies"]["experiment"] == {"agentId":lab.agent,"experimentId":exp}
    return api, workflow, exp, stage, trial_info["candidateReleaseId"]


def outcomes(lab, run):
    return lab.call("GET", f"/outcomes?agentId={lab.agent}&runId={run}")["items"]

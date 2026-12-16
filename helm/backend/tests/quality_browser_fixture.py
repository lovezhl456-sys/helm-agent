"""009 桌面验收。同源静态站、临时 Java 运行库与模型替身，退出时一并关闭。"""
import argparse
import http.client
import json
import mimetypes
import os
import signal
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, unquote
from quality_support import Lab, uid
from runtime_support import ROOT, await_value

WEB = (ROOT.parent / "frontend").resolve()
PREFIX = "/practice/model-ui/"


def browser_env():
    """优先使用调用方给的浏览器，缺省只查找本次检出预置的无头测试工具。"""
    tools = ROOT / "target/test-tools"
    env = os.environ.copy()
    if (tools/"node_modules/playwright").is_dir():
        env.setdefault("NODE_PATH", str(tools/"node_modules"))
    if (tools/"chromium").is_file():
        env.setdefault("CHROME", str((tools/"chromium").resolve()))
    return env


def prepare(lab, minimal):
    """经受信测试入口建立真实请求。签名凭据只属于夹具进程。"""
    from quality_us2 import policy, publish, end
    from quality_chain import provision
    from quality_support import stamp
    from quality_us4 import CHANGES, until
    if not minimal:
        api, _, flow = provision(lab)
    meta = {"agentId": lab.agent, "baselineReleaseId": lab.release, "releaseId": lab.release,
            "otherAgentId": lab.new_agent({"name": "商家服务 · 空白对照"})}
    if minimal:
        return meta
    publish(lab)
    policy(lab, repairMode="auto",gates=[{"itemId":"refund","mode":"must"}],
           inspection={"idleSec": 900, "sampleBps": 10000, "riskKeywords": ["投诉", "重复扣款"]},
           replayTargets=[{"resourceId":api, "revision":1, "access":"read"}],
           outcomeMappings=[{"actionType": "refund", "targetId": api,
                             "operationIdPath": "operationId", "statusPath": "response.status",
                             "allowedSources": ["node", "callback"],
                             "statusMap": {"accepted": "pending", "credited": "succeeded", "refused": "failed"}}])
    lab.model.answers["起草评测标准"] = {"items": [
        {"itemId": "refund", "title": "复核到账承诺", "condition": "用户查询退款进度",
         "judge": "回答与当时的退款回执相符", "evidence": ["退款回执"]}]}
    turn = lab.turn("投诉 · 请核实我的退款进度", session=uid(), userId="U17")
    original=lab.wait(turn["runId"])
    call=next(c for c in original["calls"] if c["type"]=="api")
    assert call["origin"]["workflowId"]==flow and call["operationId"]=="REFUND-1"
    def entries(key):
        return lab.call("GET", "/"+key+"?agentId="+lab.agent)["items"]
    await_value(lambda: entries("outcomes"),lambda rows: rows and rows[0]["status"]=="pending",timeout=35)
    assert call["result"]["response"]["status"]=="accepted"
    assert original["request"]["outputs"][0]["text"]=="已到账"
    lab.model.answers["会话深检"]={"findings":[
        {"runId":turn["runId"],"itemId":"refund","status":"fail","nodeId":call["nodeId"],
         "reason":"答复把退款受理当作到账","evidence":[{"callId":call["callId"]},{"message":"output","index":0}]}]}
    lab.model.answers["工作流归因"]={
        "rootCause":{"nodeId":"answer","fieldPath":"instruction","summary":"答复未区分受理回执和实际到账"},
        "changes":[CHANGES[1]]}
    lab.model.answers[CHANGES[1]["after"]]="已受理"
    def score(req):
        output=json.loads(req["messages"][-1]["content"])["outputs"][0]["text"]
        passed=output=="已受理"
        return {"scores":[{"itemId":"refund","status":"pass" if passed else "fail",
                           "reason":"与当时的受理回执一致" if passed else "当时还没有到账回执"}]}
    lab.model.answers["回归评测"]=score
    lab.call("POST", end(lab, turn), {"eventId": uid(), "lastTurnId": turn["turnId"]}, source=True)
    inspection = await_value(lambda: entries("inspections"),lambda rs: rs and rs[0]["status"]=="completed",timeout=35)
    repair=await_value(lambda:entries("repairs"),bool,timeout=20)[0]
    done=until(lab, "/repairs/"+repair["repairId"], {"completed"})
    candidate=lab.call("GET", "/candidates/"+done["candidateId"])
    batch=until(lab, "/replays/"+done["batchIds"][0], {"completed"})
    case=lab.call("GET", "/replays/"+batch["batchId"]+"/cases/"+batch["cases"][0]["caseId"])
    assert case["baseline"]["outputs"][0]["text"]=="已到账" and case["baseline"]["scores"][0]["status"]=="fail"
    assert case["candidate"]["outputs"][0]["text"]=="已受理" and case["candidate"]["scores"][0]["status"]=="pass"
    gate=lab.call("GET", "/gates/"+batch["gateId"])
    assert gate["decision"]=="pass"
    meta.update(candidateId=done["candidateId"],gateId=gate["gateId"],reportDigest=gate["reportDigest"],
                candidateReleaseId=candidate["releaseId"],batchId=batch["batchId"],runId=turn["runId"],
                standardVersion=batch["targetStandardVersion"],caseId=case["caseId"],repairId=done["repairId"])
    receipt = {"eventId":uid(),"operationId":"REFUND-1","actionType":"refund","sourceVersion":3,
               "occurredAt":stamp(),"payload":{"operationId":"REFUND-1","response":{"status":"credited"}}}
    for _ in range(2):
        lab.call("POST", f"/agents/{lab.agent}/outcome-events", receipt, source=True)
    result = await_value(lambda: entries("outcomes"),lambda rows: rows and rows[0]["status"]=="succeeded",timeout=35)
    meta.update(outcomeId=result[0]["outcomeId"],inspectionId=inspection[0]["inspectionId"])
    library = next(c["targetId"] for c in original["calls"] if c["type"]=="knowledge")
    meta.update(shared_preview(lab, library))
    lab.model.answers["回归评测"]=score
    policy(lab, repairMode="confirm", stageDefaults=[
        {"metricId":"successRate", "direction":"higher","minSamplesPerArm":1,
         "minObservationSec":0,"sampleUnit":"session","absoluteLimit":95}])
    return meta


def shared_preview(lab, library):
    """建立第二个引用方，保留隔离候选，浏览器测试不发布知识。"""
    from quality_us2 import policy, publish
    from quality_us4 import create, until
    original = lab.agent, lab.release
    _, kb = lab.rt.api("GET", "/knowledge-bases/" + library)
    faq = kb["chunks"][0]
    lab.agent = lab.new_agent({"name":"退款时效 · 共享知识", "libraries":[library], "contentTags":["退款"]})
    lab.release = lab.register(lab.agent)
    publish(lab)
    policy(lab, repairMode="auto", gates=[{"itemId":"refund", "mode":"observe"}])
    lab.model.answers["回归评测"] = {"scores":[{"itemId":"refund","status":"pass","reason":"已核对示例回执"}]}
    req = create(lab, {"objectKind":"knowledge", "resourceId":library, "chunkId":faq["id"],
                       "sourceRevision":faq["revision"],"fieldPath":"content",
                       "after":{"question":"退款","answer":"请以实际到账回执为准","active":True,"tags":["退款"]}})
    row = until(lab, "/repairs/"+req["repairId"], {"completed"})
    key = row["knowledgeChangeId"]
    reports = await_value(lambda: lab.call("GET", "/knowledge-changes/"+key+"/impact"),
                          lambda d: len(d["batchIds"])==len(d["references"]), timeout=35)
    assert len(reports["references"])==2
    other = lab.agent
    lab.agent, lab.release = original
    return dict(libraryId=library, chunkId=faq["id"], knowledgeOwnerId=other, knowledgeChangeId=key)


class Hub(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def handle_one_request(self):
        # 浏览器关页可直接释放空闲连接。收到请求后的代理与响应错误照常抛出。
        self.raw_requestline = b""
        try:
            super().handle_one_request()
        except ConnectionResetError:
            if self.raw_requestline:
                raise
            self.close_connection = True

    def log_message(self, *_):
        pass

    def send_bytes(self, status, raw, kind="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        if self.path == "/fixture/quality":
            self.send_header("X-Helm-Fixture", "local")
        if kind.startswith("text/html"):
            self.send_header("Content-Security-Policy", "default-src 'self'; connect-src 'self'; "
                             "script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                             "img-src 'self' blob: data:; object-src 'none'; base-uri 'none'; form-action 'self'")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/fixture/quality":
            return self.send_bytes(200, json.dumps(self.server.meta).encode())
        if path.startswith("/api/"):
            return self.proxy()
        if path == "/":
            return self.send_bytes(200, b'<a href="/practice/model-ui/agents.html">Model UI</a>', "text/html")
        if not path.startswith(PREFIX):
            return self.send_bytes(404, b"")
        item=(WEB/(unquote(path[len(PREFIX):]) or "index.html")).resolve()
        if WEB not in item.parents or not item.is_file():
            return self.send_bytes(404,b"")
        self.send_bytes(200,item.read_bytes(),mimetypes.guess_type(item.name)[0] or "application/octet-stream")

    def proxy(self):
        rt = self.server.rt
        if rt.port < 2048 or rt.port in (8080, 8794, 18080) or not rt.process or rt.process.poll() is not None:
            self.close_connection=True
            return self.send_bytes(503,b"{}")
        if not self.path.startswith("/api/model-ui/v1/"):
            return self.send_bytes(404,b"")
        body = self.rfile.read(int(self.headers.get("Content-Length",0)))
        headers={k:v for k,v in self.headers.items() if k.lower() in
                 ("content-type","idempotency-key","last-event-id","x-preflight","x-external-consent")}
        # 团队验收每名成员使用独立回环站点。只转发夹具已登录的短期会话，不接收浏览器的 Cookie。
        member = getattr(self.server, "fixture_member", None)
        if member is not None and member.rt is rt:
            headers["Cookie"] = member.cookie
        origin = self.headers.get("Origin")
        if origin:
            if origin != self.server.meta["origin"]:
                return self.send_bytes(403,b"{}")
            headers["Origin"]=rt.origin
        conn=http.client.HTTPConnection("127.0.0.1",rt.port,timeout=35)
        try:
            conn.request(self.command,self.path,body=body if self.command!="GET" else None,headers=headers)
            response=conn.getresponse()
            if 300 <= response.status < 400:
                return self.send_bytes(502,b'{"error":{"code":"FIXTURE_REDIRECT"}}')
            kind=response.getheader("Content-Type","application/json")
            if not kind.startswith("text/event-stream"):
                return self.send_bytes(response.status,response.read(),kind)
            self.send_response(response.status)
            self.send_header("Content-Type",kind)
            self.send_header("Connection","close")
            self.end_headers()
            self.close_connection=True
            while line:=response.readline():
                self.wfile.write(line)
                self.wfile.flush()
        except (BrokenPipeError,ConnectionResetError,TimeoutError):
            self.close_connection=True
        finally:
            conn.close()

    do_POST=do_PATCH=do_DELETE=do_PUT=proxy


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--jar")
    parser.add_argument("--minimal",action="store_true",help="只登记两个示例 Agent")
    args=parser.parse_args()
    signal.signal(signal.SIGTERM,lambda *_:sys.exit(0))
    signal.signal(signal.SIGINT,lambda *_:sys.exit(0))
    with Lab(seed=args.minimal,jar=args.jar) as lab, ThreadingHTTPServer(("127.0.0.1",0),Hub) as server:
        server.rt=lab.rt
        server.meta=prepare(lab,args.minimal)
        origin=f"http://127.0.0.1:{server.server_port}"
        server.meta.update(port=server.server_port,origin=origin,fixture="model-ui-quality-009",
                           url=origin+PREFIX+"agents.html",
                           workbench=origin+PREFIX+"quality.html?agent="+lab.agent+"&view=inspection")
        print(json.dumps(server.meta),flush=True)
        server.serve_forever()


if __name__=="__main__":
    main()

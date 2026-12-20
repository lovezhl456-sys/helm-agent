"""010 人工桌面验收夹具。新用户任务逐人换空库，投诉、回归及审批共用同一只读样本。"""
from contextlib import closing, contextmanager
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import argparse
import json
import signal
import sys
import threading
from urllib.parse import urlencode, urlsplit

from tests.support.desktop.payments import Payments, frozen
from tests.suites.desktop.execution_journeys import journey
from tests.support.desktop.quality_browser_fixture import Hub, PREFIX
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.runtime_support import ROOT, Runtime, request_of


class StudyHub(Hub):
    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            # 参与者关闭标签时，浏览器可能直接断开尚未复用的 HTTP 连接。
            self.close_connection=True

    def do_GET(self):
        if urlsplit(self.path).path.startswith("/fixture/"):
            return self.send_bytes(404,b"")
        return super().do_GET()

    def proxy(self):
        if self.server.readonly and self.command!="GET":
            self.close_connection=True
            return self.send_bytes(403,b'{"error":{"code":"STUDY_READ_ONLY","message":"Read only"}}')
        return super().proxy()

    do_POST=do_PATCH=do_DELETE=do_PUT=proxy


@contextmanager
def station(rt,readonly):
    with ThreadingHTTPServer(("127.0.0.1",0), StudyHub) as server:
        server.rt=rt
        server.readonly=readonly
        assert server.server_port not in (8080,8794) and rt.port not in (8080,8794)
        origin=f"http://127.0.0.1:{server.server_port}"
        server.meta={"origin":origin}
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            yield origin
        finally:
            server.shutdown()
            worker.join(timeout=3)


@contextmanager
def blank_workspace():
    with closing(Runtime(ROOT/"deploy/java-test-service.sh")) as rt:
        rt.extra_env["MODEL_UI_ALLOWED_ORIGINS"]=""
        rt.start()
        assert not rt.api("GET","/health")[1]["modelConfigured"]
        assert not rt.api("GET","/agents")[1]["items"]
        assert not rt.api("GET","/workflows")[1]["items"]
        with station(rt,False) as origin:
            yield origin+PREFIX+"overview.html"


def assert_status(url,expected,method="GET",data=None,headers=None):
    parts=urlsplit(url)
    with closing(HTTPConnection(parts.hostname,parts.port,timeout=8)) as db:
        db.request(method,parts.path+("?"+parts.query if parts.query else ""),
                   json.dumps(data or {}).encode() if method!="GET" else None,
                   {"Origin":"http://"+parts.netloc,"Content-Type":"application/json",**(headers or {})})
        reply=db.getresponse()
        assert reply.status==expected,(parts.path,reply.status)
        return reply.read()


def check_preflight(start):
    # 复现浏览器先预检再提交的两次 HTTP 请求，防止转发时丢弃预检凭证。
    target=start.split(PREFIX)[0]+"/api/model-ui/v1/template-check"
    sample=request_of()
    report=json.loads(assert_status(target,200,"POST",{"graph":sample["graph"]}))
    assert report["ready"] and not report["external"]
    key={"Idempotency-Key":uid()}
    refused=json.loads(assert_status(target+"/run",409,"POST",sample,key))
    assert refused["error"]["code"]=="PREFLIGHT_CHANGED"
    assert_status(target+"/run",202,"POST",sample,{**key,"X-Preflight":report["token"]})


def run(check,hold):
    with Lab(seed=False) as lab, closing(Payments()) as payments:
        lab.model.returned_model="Helm 测试替身"
        meta=journey(lab,payments,sample_order=True)
        case=lab.call("GET","/replays/"+meta["batchId"]+"/cases/"+meta["caseId"])
        for side in ("baseline","candidate"):
            reply=next(c for c in case[side]["decisions"] if c["nodeId"]=="answer")
            receipt=reply["result"]["receipt"]
            assert receipt["returnedModel"]==lab.model.returned_model and receipt["completionId"]
        gate=lab.call("GET","/gates/"+meta["oldGateId"])
        assert gate["candidateId"]==meta["oldCandidateId"] and gate["sampleCount"]>0
        revision=frozen(lab,meta)
        with station(lab.rt,True) as origin:
            base=origin+PREFIX
            api=origin+"/api/model-ui/v1/"
            links={"Q":base+"overview.html",
                   "R":base+"quality.html?"+urlencode(dict(view="replay",agent=meta["agentId"],
                                     batchId=meta["batchId"],caseId=meta["caseId"])),
                   "P":base+"quality.html?"+urlencode(dict(view="experiments",agent=meta["agentId"]))}
            for url in links.values():assert_status(url,200)
            assert_status(origin+"/fixture/quality",404)
            assert_status(api+"runs/"+meta["runId"],200)
            assert_status(api+"quality/approvals/"+meta["approvalId"]+"/decisions",403,"POST")
            assert_status(api+"quality/experiments/"+meta["experimentId"]+"/stop",403,"POST")
            assert_status(api+"runs",403,"POST")
            if not check:
                print("主持人核验，勿向参与者展示此终端。请独立确认回执、报告及答案。")
                print(json.dumps(dict(request=meta["runId"],criterion="refund",modelSource="测试替身",
                        pendingSamples=gate["sampleCount"],candidate=gate["candidateId"]),ensure_ascii=False))
                for key,url in links.items():
                    print(key,url)
            for subject in range(1,3 if check else 6):
                with blank_workspace() as start:
                    assert_status(start,200)
                    assert_status(start.replace("overview.html","templates.html"),200)
                    if check:
                        check_preflight(start)
                    if not check:
                        print(f"P{subject:02} · N",start,flush=True)
                        input("本人的四项任务结束并已关闭试验页面后回车。")
                    if hold:
                        break
                assert revision==frozen(lab,meta)
            assert revision==frozen(lab,meta) and not lab.model.writes and not payments.writes
            print("样本核验完成。原申请待批、实际 0%，无外部业务写入。本脚本不判定真人通过。")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--check",action="store_true",help="检查两套独立空库和只读限制后结束")
    mode.add_argument("--single",action="store_true",help="只开一套桌面供主持人核对")
    args=parser.parse_args()
    for sig in (signal.SIGTERM,signal.SIGINT):
        signal.signal(sig,lambda *_:sys.exit(0))
    run(args.check,args.single)

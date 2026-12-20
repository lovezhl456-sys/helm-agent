"""HTTP 接口管理、真实调试、修订冻结及请求日志的隔离验收。"""
import copy
import json
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from tests.support.runtime_support import Runtime, request_of


def run(binary, management_only=False):
    calls = []
    received = threading.Event()
    release = threading.Event()
    credential = "local-test-key-174"
    class OrderAPI(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            parsed = urlsplit(self.path)
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((parsed, body, self.headers.get("Authorization"), self.headers.get("X-Channel")))
            if parsed.path.endswith("/hold"):
                received.set()
                release.wait(8)
            if parsed.path.endswith("/slow"):
                time.sleep(.45)
            status = 503 if parsed.path.endswith("/error") else 200
            reply = {"data": [{"state": "approved", "amount": body["amount"]}], "echo": self.headers.get("Authorization")}
            if parsed.path.endswith("/missing"):
                reply.pop("data")
            if parsed.path.endswith("/badtype"):
                reply["data"][0]["amount"] = "50"
            data = json.dumps(reply).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except BrokenPipeError:
                pass

    target = ThreadingHTTPServer(("127.0.0.1", 0), OrderAPI)
    threading.Thread(target=target.serve_forever, daemon=True).start()
    rt = Runtime(binary)
    def api(method, path, body=None, expected=200, key=None):
        status, data = rt.api(method, path, body, key)
        assert status == expected, (path, status, data)
        assert credential not in json.dumps(data), "回执中出现凭据"
        return data

    rt.start()
    try:
        url = "http://127.0.0.1:"+str(target.server_port)+"/lookup/{order}"
        fields = [("order","path","string","order"),("region","query","string","q"),("channel","header","string","X-Channel"),("amount","body","integer","amount")]
        definition = dict(name="退款查单",method="POST",url=url,timeoutMs=200,
                          auth={"mode":"bearer"},inputs=[dict(name=n,type=t,target=p,**{"in":i}) for n,i,t,p in fields],
                          outputs=[dict(name="state",type="string",path="/data/0/state"),dict(name="amount",type="integer",path="data.0.amount")])
        asset = str(uuid.uuid4())
        path = "/http-apis/"+asset
        create = {"id":asset, "definition":definition, "secret":credential}
        rec = api("POST", "/http-apis", create, 201)
        assert api("POST", "/http-apis", create, 201) == rec
        assert rec["revision"] == 1 and rec["credentialConfigured"]
        assert [e["id"] for e in api("GET", "/http-apis?q=lookup")["items"]] == [asset]
        values = {"order":"A 1024","region":"华东 / 1","amount":50.0,"channel":"store"}
        got = api("POST",path+"/debug",{"revision":1,"values":values})
        assert got["ok"] and got["mapped"] == {"state":"approved","amount":50},got
        assert got["request"]["headers"]["Authorization"] == "[已隐藏]"
        assert calls[0][0].path == "/lookup/A%201024" and parse_qs(calls[0][0].query)["q"] == [values["region"]]
        assert calls[0][1:] == ({"amount":50},"Bearer "+credential,"store")
        bad = api("POST",path+"/debug",{"revision":1,"values":dict(values,amount="50")})
        assert bad["delivery"] == "notSent" and len(calls) == 1
        fraction = api("POST",path+"/debug",{"revision":1,"values":dict(values,amount=50.5)})
        assert fraction["error"]["code"]=="API_INPUT_TYPE" and len(calls)==1
        for order,code in [("missing","API_OUTPUT_MISSING"),("error","API_HTTP_STATUS"),("badtype","API_OUTPUT_TYPE"),("slow","API_TIMEOUT")]:
            bad = api("POST",path+"/debug",{"revision":1,"values":dict(values,order=order)})
            assert bad["error"]["code"] == code,(order,bad)
            assert bad["delivery"] == ("unknown" if order=="slow" else "received")
        assert len(calls) == 5
        before = len(calls)
        if not management_only:
            def graph(order):
                data = request_of()
                g = data["graph"]
                n = g["nodes"][1]
                n.update(type="api",name="退款查单",config={"apiId":asset,"bindings":{k:{"source":"literal","value":v} for k,v in dict(values,order=order).items()}})
                g["nodes"][-1]["config"]={"template":"{{apiResult.state}}"}
                return g
            for order in ("A1024","B1024"):
                w = api("POST","/workflows",{"graph":graph(order)},201,str(uuid.uuid4()))
                rid = rt.create(dict(workflowId=w["id"],workflowRevision=w["revision"],graph=w["graph"],input=order))
                snap = rt.wait(rid)
                assert snap["outputs"][0]["text"] == "approved",snap
                assert snap["graph"]["nodes"][1]["config"]["apiRevision"] == "1"
                out = rt.node(rid,"p")["output"]
                assert out["apiCall"]["revision"] == 1 and out["apiResult"]["amount"] == 50
                for tail in ("/request-logs/"+rid,"/runs/"+rid+"/timeline"):
                    api("GET",tail)
            assert len(calls) == before+2, calls
            rid=rt.create(dict(graph=graph("missing"),input="missing"))
            assert rt.wait(rid)["error"]["code"]=="API_OUTPUT_MISSING"
            assert rt.node(rid,"p")["node"]["error"]["apiCall"]["status"]==200
            rid_unknown=rt.create(dict(graph=graph("hold"),input="查单期间重启"))
            assert received.wait(4)
            rt.end(crash=True)
            release.set()
            count_after_crash=len(calls)
            rt.start()
            assert rt.wait(rid_unknown)["error"]["code"]=="API_OUTCOME_UNKNOWN"
            assert len(calls)==count_after_crash

            queued=graph("frozen")
            queued["nodes"].append({"id":"pause","type":"human","name":"确认查单","x":0,"y":0})
            for edge in queued["edges"]:
                if edge["to"]=="p":edge["to"]="pause"
            queued["edges"].append({"id":"go","from":"pause","port":"next","to":"p"})
            waiting=rt.create(dict(graph=queued,input="固定接口修订"))
            approval=rt.wait(waiting,{"waiting_approval"})["pendingApproval"]["approvalId"]
        edited = copy.deepcopy(definition)
        edited["name"] = "已编辑查询"
        with ThreadPoolExecutor(2) as pool:
            statuses=list(pool.map(lambda _:rt.api("PUT",path,{"revision":1,"definition":edited})[0],range(2)))
        assert sorted(statuses)==[200,409]
        assert api("GET",path)["revision"]==2
        api("POST",path+"/debug",{"revision":1,"values":values},409)
        changed=dict(edited,url="http://localhost:"+str(target.server_port)+"/lookup/{order}")
        api("PUT",path,{"revision":2,"definition":changed},400)
        assert api("DELETE",path,{"revision":2})["archived"]
        assert api("GET","/http-apis")["items"]==[]
        api("GET",path,expected=404)
        if not management_only:
            assert rt.node(rid,"p")["node"]["error"]["apiCall"]["revision"]==1
            api("POST","/runs/"+waiting+"/approvals/"+approval+"/decision",{"decision":"approve"})
            assert rt.wait(waiting)["outputs"][0]["text"]=="approved"
            assert rt.node(waiting,"p")["output"]["apiCall"]["revision"]==1
        print(json.dumps({"management":True,"graphRuns":0 if management_only else 5,"realRequests":len(calls),
                          "redaction":True,"concurrentEdits":sorted(statuses),"failedModes":["timeout","http","mapping","type"]}))
    finally:
        release.set()
        rt.close()
        target.shutdown()
        target.server_close()

if __name__ == "__main__":
    run(sys.argv[1], "--management-only" in sys.argv)

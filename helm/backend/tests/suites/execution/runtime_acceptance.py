import contextlib
import copy
import http.client
import json
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from tests.support.runtime_support import (
    CASES,
    FIXTURES,
    FIXTURE_KEY,
    Mock,
    Runtime,
    TERMINAL,
    await_value,
    human_graph,
    model_graph,
    request_of,
)


def core(rt):
    health=rt.api("GET","/health")[1]
    assert len(health["models"])==4 and not health["modelConfigured"]
    assert not any(x in json.dumps(health) for x in ["base_url","api_key","endpoint"])
    r=request_of();key=str(uuid.uuid4())
    with ThreadPoolExecutor(8) as pool:
        responses=list(pool.map(lambda _:rt.submit(r,key),range(8)))
    assert sorted(s for s,_ in responses)==[200]*7+[202],responses
    ids={v["runId"] for _,v in responses};assert len(ids)==1
    i=ids.pop();snap=rt.wait(i)
    assert snap["outputs"]==CASES["minimal"]["browserBaseline"]["outputs"],snap
    assert rt.api("GET","/runs")[1]["items"][0]["runId"]==i
    assert len(rt.api("GET","/runs")[1]["items"])==1
    r["graph"]["nodes"][1]["config"]["template"]="修改草稿"
    assert rt.submit(r,key)[0]==409
    assert rt.snap(i)["graph"]==CASES["minimal"]["request"]["graph"]
    assert rt.node(i,"p")["output"]["text"]=="已收到：验证新画布"
    last=snap["run"]["lastSeq"]
    assert rt.raw("GET",f"/runs/{i}/events?after={last}")[0]==204
    assert rt.raw("GET",f"/runs/{i}/events?after={last+1}")[0]==409
    assert rt.raw("GET",f"/runs/{i}/events?after=-1")[0]==400
    status,h,body=rt.raw("GET",f"/runs/{i}/events?after={last+1}",headers={"Last-Event-ID":"1"})
    assert status==200 and h["content-type"].startswith("text/event-stream") and h["x-accel-buffering"]=="no"
    events=[json.loads(line[6:]) for line in body.splitlines() if line.startswith(b"data: ")]
    assert [x["seq"] for x in events]==list(range(2,last+1)) and events[-1]["kind"]=="run.succeeded"
    assert rt.api("GET",f"/runs/{i}/nodes/missing")[0]==404 and rt.api("GET","/runs?limit=51")[0]==400
    assert rt.raw("GET","/health",headers={"Host":"bad.invalid"})[0]==403
    raw=json.dumps(r).encode()
    h={"Content-Type":"application/json","Idempotency-Key":str(uuid.uuid4())}
    assert rt.raw("POST","/runs",raw,h)[0]==403
    h["Origin"]="http://elsewhere.invalid"
    assert rt.raw("POST","/runs",raw,h)[0]==403
    h.update(Origin=rt.origin);h["Content-Type"]="text/plain"
    assert rt.raw("POST","/runs",raw,h)[0]==415
    h["Content-Type"]="application/json"
    limit=1024*1024
    assert rt.raw("POST","/runs",raw+b" "*(limit-len(raw)),h)[0]==202
    assert rt.raw("POST","/runs",raw+b" "*(limit-len(raw)+1),h)[0]==413
    r=request_of();r["input"]="a"*16384;assert rt.submit(r)[0]==202
    r["input"]+="a";assert rt.submit(r)[0]==413
    missing=rt.wait(rt.create(model_graph()))
    assert missing["error"]["code"]=="MODEL_NOT_CONFIGURED" and missing["outputs"]==[]
    assert rt.api("GET","/runs?limit=1")[1]["nextCursor"]
    page=rt.api("GET","/runs?limit=1")[1]
    next_page=rt.api("GET","/runs?limit=1&cursor="+page["nextCursor"])[1]
    assert page["items"][0]["runId"]!=next_page["items"][0]["runId"]
    print("core: admission, snapshot, 8 operations, SSE replay and same-origin limits passed",flush=True)

    i=rt.create(human_graph());a=rt.wait(i,{"waiting_approval"})["pendingApproval"]["approvalId"]
    rt.end();rt.start()
    assert rt.snap(i)["pendingApproval"]["approvalId"]==a
    with ThreadPoolExecutor(2) as pool:
        decisions=list(pool.map(lambda _:rt.decide(i,a,"approve")[0],range(2)))
    assert decisions==[200,200],decisions
    assert rt.decide(i,a,"reject")[0]==409
    assert rt.wait(i)["run"]["status"]=="succeeded"
    assert rt.sql("select count(*) from run_events where run_id=? and kind='approval.resolved'",(i,))==[(1,)]
    for action in ["reject","cancel"]:
        i=rt.create(human_graph()); a=rt.wait(i,{"waiting_approval"})["pendingApproval"]["approvalId"]
        if action=="reject":
            assert rt.decide(i,a,action)[0]==200 and rt.wait(i)["error"]["code"]=="APPROVAL_REJECTED"
        else:
            assert rt.api("POST",f"/runs/{i}/cancel",{})[0]==200
            assert rt.api("POST",f"/runs/{i}/cancel",{})[0]==200
            assert rt.wait(i)["run"]["status"]=="cancelled"
            assert rt.decide(i,a,"approve")[0]==409
    print("approvals: restart, concurrent duplicate acceptance, rejection, conflicts and cancellation passed",flush=True)

    live_approval_events(rt)


def live_approval_events(rt):
    """同一条 SSE 连接先补发待审批事件，再实时推送第二个审批和最终结果。"""
    request = human_graph()
    graph = request["graph"]
    first = next(n for n in graph["nodes"] if n["type"] == "human")
    second = dict(first, id="review-again", name="第二次审批")
    graph["nodes"].append(second)
    outgoing = next(e for e in graph["edges"] if e["from"] == first["id"])
    outgoing["from"] = second["id"]
    graph["edges"].append({"id": "review-link", "from": first["id"], "port": "next", "to": second["id"]})

    run = rt.create(request)
    rt.wait(run, {"waiting_approval"})
    events = []
    waiting_at = []

    def receive_until(response, target):
        # 每帧以空行结束。超时早于 15 秒心跳，未刷新消息体的服务会停在第一次审批。
        deadline = time.monotonic() + 7
        fields = {}
        data = []
        while time.monotonic() < deadline:
            raw = response.readline()
            assert raw, f"SSE 在 {target} 之前断开，已收到 {len(events)} 个事件"
            line = raw.decode("utf-8").rstrip("\r\n")
            if line.startswith(":"):
                continue
            if line:
                name, _, value = line.partition(":")
                if name == "data":
                    data.append(value.removeprefix(" "))
                else:
                    fields[name] = value.removeprefix(" ")
                continue
            if data:
                event = json.loads("\n".join(data))
                seq = len(events) + 1
                assert fields.get("id") == str(seq) and event["seq"] == seq, (seq, fields, event)
                assert fields.get("event") == event["kind"] and event["runId"] == run, event
                events.append(event)
                if event["kind"] == target:
                    return seq
            fields.clear()
            data.clear()
        raise AssertionError(f"SSE 未及时送达 {target}，已收到 {len(events)} 个事件")

    # 调用决定接口使用 Runtime 的独立 HTTP 连接；SSE 响应贯穿两次操作。
    with contextlib.closing(http.client.HTTPConnection("127.0.0.1", rt.port, timeout=7)) as conn:
        conn.request("GET", f"/api/model-ui/v1/runs/{run}/events?after=0")
        with conn.getresponse() as response:
            assert response.status == 200 and response.getheader("Content-Type").startswith("text/event-stream")
            for node in (first, second):
                before = len(events)
                waiting_at.append(receive_until(response, "run.waiting_approval"))
                requested = [e for e in events[before:] if e["kind"] == "approval.requested"]
                assert len(requested) == 1 and requested[0]["nodeId"] == node["id"], requested
                approval = requested[0]["data"]["approvalId"]
                snap = rt.snap(run)
                assert snap["run"]["status"] == "waiting_approval" and snap["run"]["lastSeq"] == len(events)
                assert snap["pendingApproval"]["approvalId"] == approval
                assert rt.decide(run, approval, "approve")[0] == 200
            last = receive_until(response, "run.succeeded")
            final = rt.snap(run)
            assert final["run"]["lastSeq"] == last and final["run"]["status"] == "succeeded"
            assert [e["nodeId"] for e in events if e["kind"] == "approval.resolved"] == [first["id"], second["id"]]
    print(f"live SSE: waiting frames {waiting_at}, terminal frame {last}; both approvals decided on an open stream", flush=True)


def graph_limits(rt):
    def node(id,kind):
        return {"id":str(id),"type":kind,"name":str(id),"x":0,"y":0,"config":{}}
    def link(k,a,b):return {"id":"e"+str(k),"from":str(a),"port":"next","to":str(b)}
    for size in [128,129]:
        r=human_graph()
        r["graph"]["nodes"] += [node("isolated"+str(i),"prompt") for i in range(size-3)]
        status,res=rt.submit(r)
        assert status==(202 if size==128 else 422)
        if status==202: rt.api("POST","/runs/"+res["runId"]+"/cancel",{})
    for size in [512,513]:
        r=request_of();r["graph"]["nodes"]=[node(i,"start" if i==0 else "human" if i==1 else "end" if i==35 else "prompt") for i in range(36)]
        edges=[link(0,0,1)]
        for i in range(1,35):
            for j in range(i+1,36):edges.append(link(len(edges),i,j))
        r["graph"]["edges"]=edges[:size];status,res=rt.submit(r)
        assert status==(202 if size==512 else 422),(size,status,res)
        if status==202:rt.api("POST","/runs/"+res["runId"]+"/cancel",{})
    for extra in [0,1]:
        r=request_of();r["input"]="q";ends=[node(i,"end") for i in range(1,9)]
        overhead=len(json.dumps([{"id":n["id"],"name":n["name"],"text":""} for n in ends],separators=(",",":")).encode())
        chars=512*1024-overhead+extra
        for i,n in enumerate(ends):n["config"]["template"]="x"*(chars//8+int(i<chars%8))
        r["graph"]["nodes"]=[node(0,"start")]+ends;r["graph"]["edges"]=[link(i,0,i) for i in range(1,9)]
        snap=rt.wait(rt.create(r));assert snap["run"]["status"]==("failed" if extra else "succeeded"),snap["error"]
        if extra: assert snap["error"]["code"]=="DATA_LIMIT"
        else:assert len(json.dumps(snap["outputs"],separators=(",",":")).encode())==512*1024
    print("limits: 128/129 nodes, 512/513 edges and 512 KiB end outputs exact/+1 passed",flush=True)

def parity(rt,mock):
    count=0
    for case in FIXTURES:
        if "browserBaseline" not in case:continue
        name=case["id"];b=case["browserBaseline"];override=case.get("serverExpected",{})
        before=len(mock.posts);mock.text=case.get("stubReply","未预期调用")
        status,response=rt.submit(case["request"])
        if "http" in override:
            assert (status,response["error"]["code"])==(override["http"],override["error"]),(name,response)
        else:
            assert status==202,(name,response)
            i=response["runId"]
            snap=rt.wait(i,TERMINAL|{"waiting_approval"})
            if snap["pendingApproval"]:
                assert rt.decide(i,snap["pendingApproval"]["approvalId"],"approve" if case["approve"] else "reject")[0]==200
                snap=rt.wait(i)
            assert snap["run"]["status"]==override.get("status",b["status"]),(name,snap)
            if "error" in override:
                assert snap["error"]["code"]==override["error"],(name,snap["error"])
            else:
                assert snap["outputs"]==b["outputs"],(name,snap["outputs"],b["outputs"])
                assert snap["takenEdges"]==b["takenEdges"],(name,snap["takenEdges"])
                mapping={"done":"succeeded","skipped":"skipped"}
                assert {n["nodeId"]:n["state"] for n in snap["nodes"]}=={k:mapping[v] for k,v in b["states"].items()},name
                order=[n[0] for n in rt.sql("select node_id from run_events where run_id=? and kind='node.succeeded' order by seq",(i,))]
                assert order==b["doneOrder"],(name,order)
                for n,record in b.get("records",{}).items():
                    detail=rt.node(i,n)
                    for field in ["input","output"]:
                        assert detail[field]==record.get(field),(name,n,field,detail[field],record.get(field))
                    assert (detail["node"]["note"] or "")==record.get("note",""),(name,n,detail["node"]["note"])
                if "normalizedGraph" in b: assert snap["graph"]==b["normalizedGraph"],name
        assert len(mock.posts)-before==override.get("providerPosts",b["modelAdapterCalls"]),name
        count+=1
    assert count==17
    print("parity: 17/17 browser baselines and server overrides, 12 node types",flush=True)


def providers(rt,mock):
    for provider,model,effort,fast,fmt,reply in [
        ("deepseek","deepseek-flash","none",False,"plain","真实 HTTP 替身"),
        ("deepseek","deepseek-v4-pro","max",False,"list","- 第一项\n- 第二项"),
        ("openai","gpt-6.2-sol","low",True,"json",'{"answer":"核验"}'),
        ("openai","gpt-6.2-astra","high",False,"plain","标准档"),
    ]:
        mock.text=reply;mock.return_tier="default" if provider=="openai" else None
        req=model_graph(provider,model,effort,fast,fmt)
        cfg=req["graph"]["nodes"][1]["config"];cfg.update(base_url="http://ignored.invalid",api_key="ignored-from-graph")
        i=rt.create(req);s=rt.wait(i);detail=rt.node(i,"p")
        assert s["run"]["status"]=="succeeded",s["error"]
        path,body,auth=mock.posts[-1];assert path=="/"+provider+"/chat/completions" and auth=="Bearer "+FIXTURE_KEY+"-"+provider
        assert body["model"]==model and body["stream"] is False and body["messages"][1]["content"]=="收到 验证新画布"
        assert ("base_url" not in s["graph"]["nodes"][1]["config"]) and ("api_key" not in str(s))
        if provider=="openai":
            assert body["service_tier"]==("priority" if fast else "default") and body["reasoning_effort"]==effort and body["max_completion_tokens"]==1024 and "max_tokens" not in body
        else:
            assert body["thinking"]["type"]==("disabled" if effort=="none" else "enabled") and "service_tier" not in body
            assert body.get("reasoning_effort")== (None if effort=="none" else effort)
        if fmt=="json":assert body["response_format"]=={"type":"json_object"}
        receipt=detail["modelCall"]
        assert receipt["request"]==body and receipt["responseText"]==reply and receipt["serviceTier"]==mock.return_tier
        assert receipt["attemptId"] and receipt["finishReason"]=="stop" and receipt["returnedModel"]==model
        assert receipt["completionId"]=="fixture-completion" and receipt["providerRequestId"] is None and receipt["usage"]["totalTokens"]==7
    before=len(mock.posts)
    for req in [model_graph("deepseek","deepseek-flash","low",True),model_graph("openai","gpt-6.2-sol","none"),model_graph("openai","unlisted","high")]:
        snap=rt.wait(rt.create(req));assert snap["error"]["code"] in {"MODEL_OPTION_UNSUPPORTED","MODEL_NOT_CONFIGURED"}
    assert len(mock.posts)==before

    def answer(txt,finish="stop"):
        return {"choices":[{"finish_reason":finish,"message":{"role":"assistant","content":txt}}]}
    cases=[
        (401,b"untrusted","plain","MODEL_AUTH"),(403,b"untrusted","plain","MODEL_AUTH"),
        (429,b"untrusted","plain","MODEL_RATE_LIMITED"),(503,b"no receipt","plain","MODEL_OUTCOME_UNKNOWN"),
        (302,b"redirect","plain","MODEL_HTTP_ERROR"),(200,answer("  "),"plain","MODEL_RESPONSE_INVALID"),
        (200,answer("cut","length"),"plain","MODEL_FINISH_REASON"),(200,b"{","plain","MODEL_RESPONSE_INVALID"),
        (200,answer("no bullets"),"list","MODEL_FORMAT_INVALID"),(200,answer("{}"),"json","MODEL_FORMAT_INVALID"),
        (200,answer("a"*65537),"plain","DATA_LIMIT"),(200,b" "*(1024*1024+1),"plain","DATA_LIMIT"),
        (200,answer("无用量"),"plain",None)]
    for status,body,fmt,code in cases:
        mock.status=status;mock.body=body;before=len(mock.posts)
        i=rt.create(model_graph(format=fmt));snap=rt.wait(i)
        assert len(mock.posts)==before+1
        if code:
            assert snap["error"]["code"]==code and snap["outputs"]==[] and snap["takenEdges"]==["e1"],(status,code,snap["error"])
        else: assert rt.node(i,"p")["modelCall"]["usage"] is None
    mock.truncate=True
    snap=rt.wait(rt.create(model_graph()))
    assert snap["error"]["code"]=="MODEL_OUTCOME_UNKNOWN"
    mock.truncate=False;mock.body=None;mock.return_tier=None
    print("providers: 4 models, correct credential routing, settings, 13 transport cases and truncated HTTP body passed",flush=True)


def race_capacity(rt,mock):
    waiting=rt.create(human_graph()); approval=rt.wait(waiting,{"waiting_approval"})["pendingApproval"]["approvalId"]
    mock.hold=threading.Event();before=len(mock.posts)
    active=[rt.create(model_graph()) for _ in range(2)]
    await_value(lambda:len(mock.posts),lambda n:n==before+2)
    queue=[rt.create(request_of()) for _ in range(31)]
    assert rt.submit(request_of())[0]==429
    assert rt.snap(queue[0])["run"]["status"]=="queued"
    for i in [queue[0],active[0]]:
        assert rt.api("POST",f"/runs/{i}/cancel",{})[0]==200
    assert rt.decide(waiting,approval,"approve")[0]==200
    mock.hold.set();mock.hold=None
    assert rt.wait(active[0])["run"]["status"]=="cancelled" and rt.wait(queue[0])["run"]["status"]=="cancelled"
    assert rt.wait(waiting)["run"]["status"]=="succeeded" and rt.wait(queue[-1])["run"]["status"]=="succeeded"
    assert rt.node(active[0],"p")["modelCall"]["status"]=="unknown" and rt.snap(active[0])["takenEdges"]==["e1"]
    print("capacity: 2 active; approval released slot; 34 accepted, 35th rejected; queued/running cancellation survived late reply",flush=True)

def profile_binding(rt,mock):
    model_file=rt.dir/"model.json"
    original=json.loads(model_file.read_text())
    try:
        req=model_graph("openai","gpt-6.2-sol","high",True)
        g=req["graph"];first=g["nodes"][1]
        g["nodes"].insert(2,{"id":"next","name":"DeepSeek","type":"llm","x":300,"y":0,
            "config":{"modelId":"deepseek/deepseek-v4-pro","reasoningEffort":"low","template":"接收 {{text}}"}})
        g["edges"][1]["to"]="next";g["edges"].append({"id":"e3","from":"next","port":"next","to":"z"})
        before=len(mock.posts);snap=rt.wait(rt.create(req))
        assert snap["run"]["status"]=="succeeded"
        calls=mock.posts[before:];assert len(calls)==2
        assert calls[0][0].startswith("/openai/") and calls[1][0].startswith("/deepseek/") and calls[1][1]["messages"][1]["content"]=="接收 "+mock.text
        req=model_graph();del req["graph"]["nodes"][1]["config"]["modelId"]
        g=req["graph"];g["nodes"].insert(1,{"id":"h","type":"human","name":"审批","x":100,"y":0})
        g["edges"][0]["to"]="h";g["edges"].append({"id":"eh","from":"h","port":"next","to":"p"})
        for changed_endpoint in [False,True]:
            rt.write_config(original);i=rt.create(req);a=rt.wait(i,{"waiting_approval"})["pendingApproval"]["approvalId"]
            other=copy.deepcopy(original);other["default_model"]="openai/gpt-6.2-sol"
            if changed_endpoint:other["providers"]["deepseek"]["base_url"]+="/changed"
            rt.write_config(other)
            assert rt.api("GET","/health")[1]["defaultModel"]=="openai/gpt-6.2-sol"
            before=len(mock.posts);assert rt.decide(i,a,"approve")[0]==200
            snap=rt.wait(i)
            if changed_endpoint:
                assert len(mock.posts)==before and snap["error"]["code"]=="MODEL_CONFIG_CHANGED"
            else:
                assert len(mock.posts)==before+1 and rt.node(i,"p")["modelCall"]["requestedModel"]=="deepseek-flash"
        single=copy.deepcopy(original);single["providers"]["openai"]["api_key"]=""
        rt.write_config(single)
        before=len(mock.posts);assert rt.wait(rt.create(model_graph()))["error"]["code"]=="MODEL_NOT_CONFIGURED"
        assert len(mock.posts)==before
        rt.write_config({"base_url":mock.url,"api_key":FIXTURE_KEY,"model":"old-model","json_mode":False})
        snap=rt.wait(rt.create(CASES["support-order"]["request"]))
        assert snap["run"]["status"]=="succeeded" and mock.posts[-1][1]["model"]=="old-model"
        print("profiles: two different providers in one graph, no fallback, frozen default, changed endpoint, live file reload and v1 file passed",flush=True)
    finally:rt.write_config(original)


def recovery(rt,mock):
    for phase,posts,result in [("intent",0,"failed"),("reply",1,"failed"),("commit",1,"succeeded")]:
        rt.end();rt.start(phase)
        before=len(mock.posts);mock.text="已提交的正文"
        i=rt.create(model_graph())
        await_value(lambda:(rt.dir/"barrier-reached").exists(),bool)
        assert len(mock.posts)==before+posts
        rt.end(crash=True);rt.start()
        snap=rt.wait(i);assert snap["run"]["status"]==result,(phase,snap)
        assert len(mock.posts)==before+posts
        if result=="failed":
            assert snap["error"]["code"]=="MODEL_OUTCOME_UNKNOWN" and snap["takenEdges"]==["e1"]
        else: assert snap["outputs"][0]["text"]==mock.text and snap["takenEdges"]==["e1","e2"]
        print("recovery",phase,i,"upstream_POSTs",posts,"resends",0,result,flush=True)


def main():
    binary,suite=sys.argv[1:]
    if suite=="authoring":
        from tests.suites.integrations.authoring_acceptance import exercise
        exercise(binary);return
    if suite=="workspace":
        from tests.suites.workflows.workspace_acceptance import exercise
        exercise(binary);return
    if suite=="proxy":
        from tests.suites.integrations.proxy_routes import routes
        routes(binary);return
    mock=Mock() if suite=="providers" else None
    rt=Runtime(binary,mock)
    try:
        rt.start()
        if suite=="approval-events":
            live_approval_events(rt)
        elif mock:
            parity(rt,mock);providers(rt,mock);profile_binding(rt,mock);race_capacity(rt,mock);recovery(rt,mock)
        else:core(rt);graph_limits(rt)
    finally:
        rt.close()
        if mock:mock.close()

if __name__=="__main__":
    main()

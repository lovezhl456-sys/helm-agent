"""R05、R06、R08。仅在 Lab 临时库和本机回环替身上验收。"""
from copy import deepcopy
import json
import subprocess

from tests.support.agent_workspace import graph, references
from tests.support.authoring_fixture import AuthoringFixture
from tests.support.quality.route_inputs import provision, turn
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.runtime_support import ROOT, await_value, request_of


def api(lab, method, url, body=None, expected=200):
    code, result = lab.rt.api(method, url, body, uid())
    assert code == expected, (method, url, code, str(result)[:400])
    return result


def dispatch(lab):
    """拒绝发出断路写入，草稿、无关孤立节点和已确认的回执仍然可用。"""
    asset = uid()
    definition = dict(name="仅本地计数", method="POST", url=lab.model.url + "/write",
                      inputs=[], outputs=[dict(name=k, type="string", path="status") for k in ("state", "note")])
    api(lab, "POST", "/http-apis", dict(id=asset, definition=definition), 201)
    req = request_of()
    g = req["graph"]
    g["nodes"][1].update(type="api", config={"apiId": asset, "bindings": {}})
    missing = g["edges"].pop()
    draft = api(lab, "POST", "/workflows", {"graph": g}, 201)
    assert draft["revision"] == 1
    for _ in range(2):
        status, body = lab.rt.submit(req)
        assert status == 422 and body["error"]["code"] == "NODE_DEAD_END" and body["error"]["nodeId"] == "p", body
    g["nodes"].append(dict(id="branch", type="branch", x=300, y=90, config={}))
    g["edges"] += [dict(missing, to="branch"), {"id":"pass", "from":"branch", "port":"yes", "to":"z"}]
    status, body = lab.rt.submit(req)
    assert status == 422 and body["error"]["nodeId"] == "branch", body
    assert lab.model.writes == []
    g["edges"] = [g["edges"][0], missing]
    # 断开的节点不在实际可达路径内，不妨碍合法执行。
    rid = lab.rt.create(req)
    assert lab.rt.wait(rid)["run"]["status"] == "succeeded"
    assert lab.rt.node(rid, "p")["output"]["apiCall"]["delivery"] == "received"
    assert len(lab.model.writes) == 1
    # 同一响应映射到两字段，合并后超过节点输出限额，但已收到的写回执仍可查证。
    old = lab.model.state
    try:
        lab.model.state = "x" * 34000
        rid = lab.rt.create(req)
        assert lab.rt.wait(rid)["error"]["code"] == "DATA_LIMIT"
        receipt = lab.rt.node(rid, "p")["output"]["apiCall"]
        assert receipt["delivery"] == "received" and receipt["status"] == 200
    finally:
        lab.model.state = old
    assert len(lab.model.writes) == 2
    # 已收到响应但还没完成选边就中断。恢复后可见回执且绝不补发。
    lab.rt.end()
    lab.rt.start(barrier="api-write-receipt")
    rid = lab.rt.create(req)
    await_value(lambda: (lab.rt.dir / "barrier-reached").exists(), bool)
    lab.rt.end(crash=True)
    lab.rt.start()
    failure = lab.rt.wait(rid)["error"]
    assert failure["code"] == "API_RECEIPT_RECORDED" and failure["apiCall"]["status"] == 200
    assert len(lab.model.writes) == 3


def identifiers(lab):
    """同一组内容同时经过 Java 真实意图路径与桌面本地提取器。"""
    resources = provision(lab)
    examples = [
        ("查 BA1024 的退款", ""), ("查 A1024X", ""), ("查 A1024-B", ""),
        ("查 _A1024", ""), ("订单 A1024 写错了，改查 B2048 的退款进度", ""),
        ("没有提供订单号", ""), ("订单a1024的退款", "A1024"),
        ("同一订单 A1024，确认是 a1024", "A1024"), ("请查B2048。", "B2048"),
    ]
    session = uid()
    for message, order in examples:
        turn(lab, resources, session, message, "intent" if order else "default", order or None)
    turn(lab, resources, uid(), "转专员核对 A1024 和 B2048", "rule")
    req = request_of()
    req["graph"]["nodes"][1].update(type="text", config={"source":"{{question}}", "operation":"orderId"})
    js = """
        global.window=global;
        require('./shared/workflow/catalog.js');
        require('./shared/workflow/workflow.js');
        const {graph, examples}=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
        (async()=>{
          for(const [msg,expected] of examples){
            const outputs=await FlowKit.runGraph(graph,msg,{pace:0});
            require('node:assert/strict').equal(outputs[0].text,expected,msg);
          }
        })().catch(err=>{console.error(err);process.exitCode=1;});
    """
    subprocess.run(["node", "-e", js], cwd=ROOT.parent / "frontend",
                   input=json.dumps(dict(graph=req["graph"],examples=examples)), text=True, check=True, timeout=20)
    return len(examples)


def provenance(lab, tool):
    """根图资源、真实嵌套流程以及伪造或移除来源，覆盖三条受理入口。"""
    server = api(lab, "POST", "/mcp/servers", dict(name="回显", endpoint=tool.url+"/mcp",
                 token="test-mcp-credential", tools=[tool.echo]))
    ref = server["id"] + "/echo"
    flow = graph("测试回显", "{{text}}")
    flow["nodes"].append(dict(id="worker", name="子流程模型", type="llm", x=100, y=30,
                            config=dict(instruction="使用回显工具", template="{{question}}", format="plain", mcpTools=[ref],
                                        origin=dict(workflowId=uid(), revision=88, nodeId="worker"))))
    flow["edges"] = [{"id":x+"_"+y, "from":x, "port":"next", "to":y} for x,y in [("in","worker"),("worker","out")]]
    child = api(lab, "POST", "/workflows", dict(graph=flow), 201)
    middle = api(lab, "POST", "/workflows", dict(graph=references("嵌套引用",child["id"])), 201)
    a = lab.new_agent(dict(tools=[], flows=[dict(workflowId=middle["id"],intent="refund",description="处理退款",priority=1)]))
    agent_url = "/agents/" + a
    agent = api(lab, "GET", agent_url)
    wf = "/workflows/" + agent["workflowId"]
    pristine = api(lab, "GET", wf)["graph"]
    generated = next(n["config"] for n in pristine["nodes"] if n["config"].get("origin",{}).get("nodeId") == "worker")
    assert generated["origin"] == dict(workflowId=child["id"], revision=child["revision"], nodeId="worker")
    session = api(lab, "POST", agent_url+"/sessions", {"id":uid()}, 201)
    send = agent_url+"/sessions/"+session["id"]+"/turns"
    lab.model.tool = True
    lab.model.intent = "refund"
    # 业务工作流升级不能使已经生成的 Agent 失去原修订的权限。
    api(lab, "PATCH", "/workflows/"+child["id"], dict(name="回显新版",revision=child["revision"]))
    run = api(lab, "POST", send, dict(id=uid(),message="退款"), 202)
    assert lab.rt.wait(run["runId"])["run"]["status"] == "succeeded"
    assert len(tool.calls) == 1
    assert lab.call("GET",agent_url+"/releases")["workflowId"] == agent["workflowId"]
    def attempt(case):
        g = deepcopy(pristine)
        answer = next(n["config"] for n in g["nodes"] if n["id"] == "answer")
        worker = next(n["config"] for n in g["nodes"] if n["config"].get("origin",{}).get("nodeId") == "worker")
        if case == "fake":
            answer.update(mcpTools=[ref], origin=dict(workflowId=uid(),revision=77,nodeId="answer"))
        elif case == "copied":
            answer.update(mcpTools=[ref], origin=deepcopy(worker["origin"]))
        elif case == "removed":
            worker.pop("origin")
        elif case == "changed":
            worker["origin"]["revision"] += 1
        elif case == "resource":
            worker["mcpTools"] = [uid()+"/echo"]
        else:
            answer["mcpTools"] = [ref]
        revision = api(lab, "GET", wf)["revision"]
        updated = api(lab, "PUT", wf, dict(graph=g,revision=revision))
        err = api(lab, "POST", send, dict(id=uid(),message="退款"), 422)
        assert err["error"]["code"] == "AGENT_TEMPLATE_INVALID", (case, err)
        lab.call("GET",agent_url+"/releases",code=422)
        code, error = lab.rt.submit(dict(graph=updated["graph"],input="退款",workflowId=agent["workflowId"],
                                         workflowRevision=updated["revision"]))
        assert code == 422 and error["error"]["code"] == "AGENT_TEMPLATE_INVALID", (case, error)
        assert len(tool.calls) == 1
    for case in ("unbound","fake","copied","removed","changed","resource"):
        attempt(case)


def run():
    with Lab(seed=False) as lab:
        dispatch(lab)
        count = identifiers(lab)
        tool = AuthoringFixture()
        try:
            provenance(lab, tool)
        finally:
            tool.close()
        return {"rejectedDeadEndWrites":3, "orderCasesPerEngine":count, "resourceChecks":18,
                "allowedNestedToolCalls":len(tool.calls)}


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False))

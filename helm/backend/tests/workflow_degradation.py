"""故障注入只在隔离的 Helm 服务和模型替身上运行。"""
import copy
import json

from agent_preprocessors import check_api, edge, node
from quality_support import Lab, uid
from quality_us2 import publish
from quality_us4 import CHANGES, configure, create, until

SCHEMA = {"type": "object", "properties": {"state": {"type": "string"}},
          "required": ["state"], "additionalProperties": False}
GOOD_EMOTION = {"label": "anxious", "intensity": "high", "reason": "用户明确表示很着急。"}
RAW = "这笔先别取消。\n我问的是 C81002 的费用！"
BAD_EMOTION = '{"label":"anxious","intensity":"high","reason":"用户明确着急。"]}'
BUSINESS = "验收订单事实，不足时由节点处理。"
SAFE = "这次未能核对订单状态，请先查看原订单记录。"


def business_graph():
    model = {"instruction": BUSINESS, "template": "{{question}}", "format": "structured",
             "outputSchema": SCHEMA, "onError": {"mode": "reply", "text": SAFE}}
    nodes = [node("begin", "start"),
             node("draft", "variable", {"key": "checkpoint", "scope": "session", "value": "{{question}}"}),
             node("facts", "llm", model),
             node("finish", "end", {"template": "{{system.rewrite}}|{{system.emotion.label}}|{{nodes.facts.structured.state}}"})]
    links = [edge("begin", "draft"), edge("draft", "facts"), edge("facts", "finish")]
    return {"version": 1, "name": "核对订单并返回本轮证据", "nodes": nodes, "edges": links}


def origin_node(snap, origin, kind):
    return next(n["id"] for n in snap["graph"]["nodes"]
                if n["type"] == kind and n["config"].get("origin", {}).get("workflowId") == origin)


def diagnostics(lab, run):
    return [json.loads(row[0]) for row in lab.sql(
        "SELECT payload_json FROM run_events WHERE run_id=? AND kind='node.degraded' ORDER BY seq", (run,))]


def external_nodes(lab, api):
    asset = uid()
    definition = {"name":"隔离的提交回执", "method":"POST", "url":lab.model.url + "/fixture/write",
                  "auth":{"mode":"none"}, "timeoutMs":3000,
                  "inputs":[{"name":"note","in":"body","target":"note","type":"string","required":True}],
                  "outputs":[{"name":"ticket","type":"string","path":"missingTicket","required":True}]}
    api("POST", "/http-apis", {"id":asset,"definition":definition}, 201)
    cfg = {"apiId":asset,"bindings":{"note":{"source":"literal","value":"fixture"}},
           "onError":{"mode":"reply","text":SAFE}}
    graph = {"name":"核实写接口回执", "version":1,
             "nodes":[node("start","start"),node("write","api",cfg),node("again","api",cfg),node("end","end")],
             "edges":[edge("start","write"),edge("write","again"),edge("again","end")]}
    before = len(lab.model.writes)
    key = uid()
    req = {"graph":graph,"input":"测试提交"}
    code, created = lab.rt.submit(req,key)
    assert code == 202, created
    rid = created["runId"]
    result = lab.rt.wait(rid)
    assert result["outputs"][0]["text"] == SAFE and result["outputs"][0]["terminal"]
    assert len(lab.model.writes) == before + 1
    detail = lab.rt.node(rid,"write")["output"]
    assert detail["degradation"]["code"] == "API_OUTPUT_MISSING" and detail["apiCall"]["delivery"] == "received"
    assert "ticket" not in detail.get("apiResult",{}) and lab.rt.node(rid,"again")["node"]["state"] == "skipped"
    assert lab.rt.submit(req,key)[1]["runId"] == rid and len(lab.model.writes) == before + 1

    flow = api("POST","/workflows",{"graph":graph},201,uid())
    agent = lab.new_agent({"name":"保留关键字规则的 Agent","persona":"核实后办理。","flows":[{
        "workflowId":flow["id"],"intent":"submit","priority":10,"description":"确认提交",
        "rule":{"kind":"rule","priority":1,"field":"question","op":"contains","value":"确认"}}]})
    path = "/agents/" + agent + "/sessions"
    sid = uid()
    api("POST",path,{"id":sid},201)
    lab.model.answers["候选意图"] = "bad"
    rid = api("POST",path+"/"+sid+"/turns",{"id":uid(),"message":"确认提交"},202)["runId"]
    guarded = lab.rt.wait(rid)
    del lab.model.answers["候选意图"]
    assert guarded["outputs"][0]["terminal"] and guarded["outputs"][0]["degradation"]["nodeId"] == "intent"
    assert len(lab.model.writes) == before + 1

    # 索引器不可用时，接下来的场景仍取得正常形状的空召回。
    library = api("POST","/knowledge-bases",{"name":"隔离的订单知识"},201)
    api("POST","/knowledge-bases/"+library["id"]+"/faqs",
        {"revision":library["revision"],"question":"订单在哪看","answer":"在订单列表中查看。"},201)
    agent = lab.new_agent({"name":"检索故障验收","persona":"按实际信息答复。","libraries":[library["id"]]})
    path = "/agents/"+agent+"/sessions"
    sid = uid()
    api("POST",path,{"id":sid},201)
    encoder = lab.encoder / "encode.py"
    original = encoder.read_text()
    try:
        encoder.write_text("raise RuntimeError('fixture offline')")
        rid = api("POST",path+"/"+sid+"/turns",{"id":uid(),"message":"订单在哪看"},202)["runId"]
        assert lab.rt.wait(rid)["run"]["status"] == "succeeded"
        recall = lab.rt.node(rid,"recall")["output"]
        assert recall["hits"] == [] and recall["knowledgeText"] == "" and recall["degradation"]["mode"] == "empty"
    finally:
        encoder.write_text(original)


def local_nodes(lab):
    branch = node("branch","branch",{"field":"vars.missing","operator":"equals","match":"ready",
                                    "onError":{"mode":"reply","text":SAFE}})
    graph = {"version":1,"name":"变量缺失时的分支行为",
             "nodes":[node("start","start"),branch,node("yes","end"),node("no","end")],
             "edges":[edge("start","branch"),edge("branch","yes","yes"),edge("branch","no","no")]}
    rid = lab.rt.create({"input":RAW,"graph":graph})
    result = lab.rt.wait(rid)
    assert result["outputs"][0]["text"] == SAFE and result["outputs"][0]["terminal"], result
    assert lab.rt.node(rid,"branch")["node"]["error"]["code"] == "NODE_INPUT_MISSING"
    branch["config"]["operator"] = "exists"
    rid = lab.rt.create({"input":RAW,"graph":graph})
    assert lab.rt.wait(rid)["outputs"][0]["id"] == "no" and not diagnostics(lab,rid)


def run():
    with Lab(seed=False) as lab:
        api = lambda method, path, data=None, status=200, key=None: check_api(lab, method, path, data, status, key)
        sources = {w["outputKey"]: api("GET", "/workflows/" + w["id"])
                   for w in api("GET", "/workflows?kind=general")["items"]}
        keys = {key: next(n["config"]["instruction"] for n in w["graph"]["nodes"] if n["type"] == "llm")
                for key, w in sources.items()}
        business = api("POST", "/workflows", {"graph": business_graph()}, 201, uid())
        config = {"name": "异常降级验收", "persona": "按实际结果回答用户。",
                  "preprocessors": [sources[k]["id"] for k in ("rewrite", "emotion")],
                  "flows": [{"workflowId": business["id"], "intent": "order", "description": "核对订单", "priority": 10}]}
        lab.agent = lab.new_agent(config)
        lab.model.intent = "order"
        lab.model.answers[BUSINESS] = {"state": "verified"}
        session = uid()
        base = f"/agents/{lab.agent}/sessions"
        api("POST", base, {"id": session}, 201)
        chat = base + "/" + session

        def send(raw=RAW):
            rid = api("POST", chat + "/turns", {"id": uid(), "message": raw}, 202)["runId"]
            snap = lab.rt.wait(rid)
            assert snap["run"]["status"] == "succeeded", (snap.get("error"), snap["nodes"])
            return rid, snap

        def results(rid, snap):
            return {k: lab.rt.node(rid, origin_node(snap, w["id"], "flowReturn"))["output"]["system"][k]
                    for k, w in sources.items()}

        def precheck(rewrite, emotion, expected_text, expected_label, count):
            lab.model.answers[keys["rewrite"]] = rewrite
            lab.model.answers[keys["emotion"]] = emotion
            rid, snap = send()
            system = results(rid, snap)
            assert system["rewrite"] == expected_text, system
            assert system["emotion"]["label"] == expected_label, system
            if expected_label == "unknown":
                assert system["emotion"]["intensity"] == "unknown" and system["emotion"]["reason"]
            else:
                assert system["emotion"] == emotion
            child = lab.rt.node(rid, origin_node(snap, business["id"], "flowOutput"))
            assert child["output"]["text"] == f"{expected_text}|{expected_label}|verified", child
            assert len(diagnostics(lab, rid)) == count, (rid, diagnostics(lab, rid))
            assert api("GET", chat)["turns"][-1].get("degradedCount", 0) == count
            return rid, snap

        valid_rewrite = {"question": "查询 C81002 的费用，暂不取消。"}
        precheck(valid_rewrite, GOOD_EMOTION, valid_rewrite["question"], "anxious", 0)
        rid, snap = precheck('{"question":"错误"} trailing', GOOD_EMOTION, RAW, "anxious", 1)
        failed_id = origin_node(snap, sources["rewrite"]["id"], "llm")
        failed_model = lab.rt.node(rid, failed_id)
        assert failed_model["modelCall"]["status"] == "failed" and failed_model["output"]["degradation"]["code"]
        assert failed_model["node"]["degraded"] and [n["nodeId"] for n in snap["nodes"] if n["degraded"]] == [failed_id]
        trace = api("GET", "/request-logs/" + rid)
        assert [n["nodeId"] for n in trace["nodes"] if n["degraded"]] == [failed_id]
        rid, snap = precheck(valid_rewrite, BAD_EMOTION, valid_rewrite["question"], "unknown", 1)
        failed_model = lab.rt.node(rid, origin_node(snap, sources["emotion"]["id"], "llm"))
        assert failed_model["modelCall"]["responseText"] == BAD_EMOTION
        precheck({"question": " \n "}, dict(GOOD_EMOTION, label="furious"), RAW, "unknown", 2)
        precheck({"question": 42}, {"label": "angry"}, RAW, "unknown", 2)
        precheck(valid_rewrite, dict(GOOD_EMOTION, intensity="9"), valid_rewrite["question"], "unknown", 1)
        legitimate = {"label": "unknown", "intensity": "unknown", "reason": "本轮语气不明确。"}
        precheck(valid_rewrite, legitimate, valid_rewrite["question"], "unknown", 0)

        # 即使内置流程被编辑，结束节点返回的实际值仍须满足系统变量契约。
        broken = sources["emotion"]
        edited = copy.deepcopy(broken["graph"])
        next(n for n in edited["nodes"] if n["type"] == "end")["config"]["template"] = "意外的文本"
        head = api("PUT", "/workflows/" + broken["id"], {"revision": broken["revision"], "graph": edited})
        standalone = {"workflowId": head["id"], "workflowRevision": head["revision"], "graph": head["graph"], "input": RAW}
        lab.model.answers[keys["emotion"]] = GOOD_EMOTION
        direct = lab.rt.wait(lab.rt.create(standalone))
        assert direct["run"]["status"] == "succeeded" and direct["outputs"][0]["value"]["label"] == "unknown", direct.get("outputs")
        assert diagnostics(lab, direct["run"]["runId"])

        # 子节点已经临时赋值时遭遇业务异常，到本轮安全答复为止。上一次成功轮的变量保持可读。
        persisted = lab.sql("SELECT vars_json FROM agent_scoped_sessions WHERE scope_key=?", ("debug:" + session,))[0][0]
        lab.model.answers[BUSINESS] = '{"state":"'
        rid, snap = send("换一单，先帮我查当前状态")
        assert [item["text"] for item in snap["outputs"]] == [SAFE], snap["outputs"]
        facts_id = origin_node(snap, business["id"], "llm")
        facts = lab.rt.node(rid, facts_id)
        assert facts["output"]["degradation"]["mode"] == "reply" and facts["modelCall"]["status"] == "failed"
        child_end = origin_node(snap,business["id"],"flowOutput")
        assert lab.rt.node(rid,child_end)["node"]["state"] == "skipped"
        assert lab.sql("SELECT vars_json FROM agent_scoped_sessions WHERE scope_key=?", ("debug:" + session,))[0][0] == persisted
        lab.model.answers[BUSINESS] = {"state": "verified"}
        send("继续核对原订单")

        # 普通工作流采用配置的类型化默认值，可供下游直接引用。配置错误不能进入运行快照。
        typed = business_graph()
        facts = next(n for n in typed["nodes"] if n["id"] == "facts")
        facts["config"]["onError"] = {"mode": "value", "value": {"state": "pending"}}
        wrong = copy.deepcopy(typed)
        wrong["nodes"][2]["config"]["onError"]["value"] = {"state": True}
        status, error = lab.rt.api("POST", "/workflows", {"graph": wrong}, uid())
        assert status in (400,422) and error.get("error"), (status, error)
        lab.model.answers[BUSINESS] = "[]"
        rid = lab.rt.create({"input": RAW, "graph": typed})
        snap = lab.rt.wait(rid)
        assert snap["outputs"][0]["text"] == "||pending" and diagnostics(lab, rid)
        assert lab.rt.node(rid,"facts")["output"]["structured"] == {"state":"pending"}
        facts["config"]["onError"] = {"mode":"stop"}
        rid = lab.rt.create({"input": RAW, "graph": typed})
        assert lab.rt.wait(rid)["run"]["status"] == "failed" and not diagnostics(lab, rid)

        # 冻结的线上版本和质量回放共用同套降级。两侧重用原模型坏响应，并保留原回执。
        lab.model.answers[BUSINESS] = {"state": "verified"}
        lab.model.answers[keys["emotion"]] = BAD_EMOTION
        lab.release = lab.register(lab.agent)
        online = lab.turn(RAW, session=uid())
        original = lab.wait(online["runId"])
        assert original["request"]["status"] == "succeeded" and diagnostics(lab, online["runId"])
        expected = results(online["runId"],lab.rt.snap(online["runId"]))
        assert expected["emotion"]["label"] == "unknown" and expected["rewrite"] == valid_rewrite["question"]
        publish(lab)
        configure(lab, repairMode="auto", gates=[{"itemId":"refund","mode":"observe"}])
        lab.model.answers["回归评测"] = {"scores":[{"itemId":"refund","status":"pass","reason":"继续核对订单"}]}
        job = create(lab,CHANGES[1],cases=[{"runId":online["runId"]}])
        repair = until(lab,"/repairs/"+job["repairId"],{"completed"})
        path = "/replays/"+repair["batchIds"][0]
        batch = until(lab,path,{"completed"})
        sides = lab.call("GET",path+"/cases/"+batch["cases"][0]["caseId"])
        for side in ("baseline","candidate"):
            result = sides[side]
            assert not result.get("error"), result.get("error")
            assert any(s.get("output",{}).get("degradation",{}).get("nodeId")==s["nodeId"]
                       for s in result["steps"]), result.get("outputs")

        external_nodes(lab, api)
        local_nodes(lab)
        # 整个模型服务返回 HTTP 错误时，前置仍可汇合。普通答复取安全结束语。
        lab.model.status = 503
        rid, snap = send("模型暂不可用时的请求")
        values = results(rid,snap)
        assert values["rewrite"] == "模型暂不可用时的请求" and values["emotion"]["label"] == "unknown"
        assert snap["outputs"][0]["text"] and len(diagnostics(lab,rid)) >= 3
        print("两路异常独立降级、输出契约、普通节点默认值与安全结束、会话一致性和冻结回放均通过。")


if __name__ == "__main__":
    run()

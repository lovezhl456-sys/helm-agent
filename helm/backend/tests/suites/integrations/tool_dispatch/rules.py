"""比较输入依据、实际暴露的工具、原生参数与回环实收。"""
import json
from uuid import uuid4

from tests.support.runtime_support import model_graph
from tests.support.models.tool_stream import DEEPSEEK, QWEN, RESPONSES, VALUES, tool_lab
from tests.support.models.ticket import FORGED, REQUIRED, TEXT, issue, say

STRICT = dict(toolCallMode="strict", backupModelId="/".join(DEEPSEEK))
ALL = ["missingCall", "invalidArguments", "unavailable"]


def before(request, cfg):
    graph = request["graph"]
    graph["nodes"].insert(1, dict(id="origin", name="已核对的上游", type="llm", x=100, y=0, config=cfg))
    graph["edges"][0]["to"] = "origin"
    graph["edges"].append(dict(id="next", port="next", **{"from": "origin", "to": "p"}))


def run():
    with tool_lab() as lab:
        check(*lab)


def check(rt, model, mcp):
    schema = {"type":"object", "properties":{"text":{"type":"string"}, "amount":{"type":"number"}} ,
              "required":["text"], "additionalProperties":False}
    conditional = dict(schema, **{"if":{"required":["amount"]},
                                 "then":{"properties":{"amount":{"multipleOf":0.05}}},
                                 "else":{"properties":{"text":{"minLength":3}}}})
    code, server = rt.api("POST", "/mcp/servers", dict(name="核对输入", endpoint=mcp.url + "/mcp",
                          token="test-mcp-credential", tools=[mcp.echo, dict(mcp.echo, name="other", inputSchema=schema),
                          dict(mcp.echo, name="conditional", inputSchema=conditional)]))
    assert code == 200, server.get("error")
    echo, other, every = [server["id"] + "/" + name for name in ("echo", "other", "conditional")]
    counts = dict(success=0, blocked=0, invalid=0, switched=0)

    def build(policy=None, tools=None, question=VALUES[0], **options):
        req = model_graph(*QWEN)
        req["input"] = question
        cfg = req["graph"]["nodes"][1]["config"]
        if tools is not None:
            cfg["mcpTools"] = tools
        if policy is not None:
            cfg["toolPolicy"] = policy
        cfg.update(options)
        return req

    def exercise(req, *script, calls=(), error=None, trigger=None, answer=None):
        model.mark = len(model.requests)
        model.case = script
        start = len(mcp.calls)
        rid = rt.create(req)
        snap = rt.wait(rid)
        detail = rt.node(rid, "p")
        posts = [r[1] for r in model.requests[model.mark:]]
        trace = (snap["run"]["status"], detail["node"].get("error"), len(posts), len(mcp.calls)-start)
        assert len(posts) == len(script), trace
        assert mcp.calls[start:] == list(calls), trace
        assert FORGED not in json.dumps([detail,snap,posts],ensure_ascii=False), trace
        events = [event["data"] for event in detail.get("toolEvents",[])
                  if event["data"].get("reason")=="guardFallback"]
        assert [e.get("trigger") for e in events] == ([trigger] if trigger else []), trace
        if trigger:
            counts["switched"] += 1
            assert posts[0]["model"] == QWEN[1] and all(p["model"] != QWEN[1] for p in posts[1:]), trace
            if "messages" in posts[1]:
                assert posts[0]["messages"] == posts[1]["messages"]
        if error:
            assert trace[0]=="failed" and trace[1]["code"]==error and not snap["outputs"], trace
            counts["blocked"] += 1
        else:
            assert trace[0]=="succeeded" and len(snap["outputs"])==1, trace
            if answer is not None:
                assert snap["outputs"][0]["text"]==answer, trace
            counts["success"] += 1
        return posts

    first = {"text":VALUES[0]}
    single = [dict(name="echo",arguments=first)]
    match = dict(REQUIRED, match={"/text":"question"})
    for mode in ("strict","compat"):
        request = build(match,[echo],toolCallMode=mode)
        exercise(request,"normal","normal",calls=single)
        exercise(request,"other-args",error="MCP_SOURCE_MISMATCH")
        if mode=="compat":
            exercise(request,"candidate","normal","normal",calls=single)
    exercise(build(dict(REQUIRED,match={"/text":"vars.absent"}),[echo]),error="MCP_SOURCE_MISSING")

    # 来源是上游实际输出。模型的合法 JSON 不能擅自把 50 改为 500。
    origin = dict(format="structured",instruction="核对上游",template="{{question}}",outputSchema={
        "type":"object","properties":{"amount":{"type":"integer"},"ids":{"type":"array","items":{"type":"string"}}},
        "required":["amount","ids"]})
    def batch(ids, amount=50):
        return say(json.dumps(dict(ids=ids,amount=amount)))

    src = "nodes.origin.structured."
    objects = dict(REQUIRED,objects=dict(path="/text",source=src+"ids"),match={"/amount":src+"amount"})
    request = build(objects,[other],**STRICT,backupTriggers=ALL)
    before(request,origin)
    a, b, c = [dict(text=name,amount=50) for name in ("A1","B2","C3")]
    sent = [dict(name="other",arguments=arg) for arg in (b,a)]
    exercise(request,batch(["A1","B2"]),issue(b,a),"normal",calls=sent)
    for invalid in ((a,a),(a,),(a,c),(a,b,c)):
        exercise(request,batch(["A1","B2"]),issue(*invalid),error="MCP_OBJECTS_MISMATCH")
    for ids in (["A1","A1"],[],[str(i) for i in range(9)]):
        exercise(request,batch(ids),error="MCP_OBJECTS_MISMATCH")
    exercise(request,batch(["A1","B2"]),issue(a,dict(b,amount=500)),error="MCP_SOURCE_MISMATCH")
    exercise(request,batch(["A1","B2"]),issue(a,b),issue(a,b,start=2),calls=sent[::-1],error="MCP_CALL_LIMIT")

    auth = dict(source="question",rules=[dict(value="改签",tools=[other]),dict(value="查单",tools=[echo])])
    allowed = dict(REQUIRED,authorization=auth)
    request = build(allowed,[echo,other],question="改签",**STRICT,backupTriggers=ALL)
    posts = exercise(request,"normal","normal",calls=[dict(name="other",arguments=first)])
    assert all([f["function"]["name"] for f in p["tools"]]==["m2_other"] for p in posts)
    exercise(request,issue(first,name="m1_echo"),error="MCP_NOT_SELECTED")
    exercise(build(allowed,[echo,other],question="退款"),error="MCP_AUTHORIZATION")
    posts = exercise(request,"glm","normal","normal",calls=[dict(name="other",arguments=first)],trigger="blockedText")
    assert all([f["function"]["name"] for f in p["tools"]]==["m2_other"] for p in posts)

    # 仅附加选中的故障才允许切一次。首批无效时不能先发其中有效的一笔。
    request = build(match,[echo],**STRICT,backupTriggers=ALL)
    for case, trigger in ((say(FORGED),"missingCall"),("wrong-type","invalidArguments"),("invalid","invalidArguments"),
                          (429,"unavailable"),(503,"unavailable"),("disconnected","unavailable")):
        exercise(request,case,"normal","normal",calls=single,trigger=trigger)
    exercise(request,401,error="MODEL_AUTH")
    exercise(request,403,error="MODEL_AUTH")
    exercise(request,"other-args",error="MCP_SOURCE_MISMATCH")
    exercise(request,"unknown",error="MCP_NOT_SELECTED")
    exercise(request,429,503,trigger="unavailable",error="MODEL_OUTCOME_UNKNOWN")
    exercise(request,"normal",503,calls=single,error="MODEL_OUTCOME_UNKNOWN")
    exercise(request,"normal",issue({"text":42},start=1),calls=single,error="MCP_ARGUMENTS")
    exercise(request,"normal","kimi",calls=single,error="MODEL_TOOL_BLOCKED")
    for case, code in ((429,"MODEL_RATE_LIMITED"),("wrong-type","MCP_ARGUMENTS"),(say(FORGED),"MCP_CALL_REQUIRED")):
        exercise(build(REQUIRED,[echo],**STRICT),case,error=code)
    cross = build(match,[echo],toolCallMode="strict",backupModelId="/".join(RESPONSES),backupTriggers=["missingCall"])
    posts = exercise(cross,say(FORGED),"normal","normal",calls=single,trigger="missingCall")
    assert "messages" in posts[0] and "input" in posts[1]

    # 仅讲解节点可选择严格模式的代码示例支持，默认保持阻断。
    fence = chr(96)*3
    example = '示例：\n'+fence+'json\n{"name":"lookup","arguments":{}}\n'+fence
    demo = build(toolCallMode="strict",allowFencedExamples=True)
    exercise(demo,say(example),answer=example)
    exercise(demo,say(example+"\n<tool_call>"),error="MODEL_TOOL_BLOCKED")
    exercise(build(toolCallMode="strict"),say(example),error="MODEL_TOOL_BLOCKED")
    exercise(build(REQUIRED,[every]),issue(dict(text="A01",amount=5.25)),"normal",
             calls=[dict(name="conditional",arguments=dict(text="A01",amount=5.25))])
    exercise(build(REQUIRED,[every]),issue(dict(text="A01",amount=5.21)),error="MCP_ARGUMENTS")
    exercise(build(REQUIRED,[every]),issue(dict(text="x")),error="MCP_ARGUMENTS")

    def invalid(req,expected="GRAPH_INVALID"):
        mark = len(model.requests),len(mcp.calls)
        status, rejected = rt.submit(req,str(uuid4()))
        assert status in (400,422) and rejected["error"]["code"]==expected, (status,rejected)
        assert mark==(len(model.requests),len(mcp.calls))
        counts["invalid"] += 1

    for policy in (dict(mode="auto",match={"/text":"question"}),dict(REQUIRED,lockReply=True),
                   dict(REQUIRED,match={"text":"question"}),dict(REQUIRED,match={"/text":"vars.__proto__"}),
                   dict(REQUIRED,match={}),dict(REQUIRED,objects=dict(source="text",path="/text"),match={"/text":"question"}),
                   dict(REQUIRED,authorization=auth),dict(REQUIRED,authorization=dict(source="text",rules=auth["rules"]*2)),
                   dict(REQUIRED,operation=dict(keyPath="/id")),dict(TEXT,lockReply="false"),
                   dict(match,operation=dict(keyPath="/text"),batchSize=2)):
        invalid(build(policy,[echo]))
    for options in (dict(allowFencedExamples=True,toolCallMode="compat"),
                    dict(allowFencedExamples=True,toolCallMode="strict",mcpTools=[echo]),
                    dict(backupTriggers=["missingCall"],**STRICT),dict(backupTriggers=["invalidArguments"],**STRICT),
                    dict(backupTriggers=["unavailable","unavailable"],**STRICT),dict(backupTriggers=["other"],**STRICT),
                    dict(backupTriggers=["unavailable"],toolCallMode="strict")):
        invalid(build(**options))
    invalid(build(dict(REQUIRED,match={"/text":"nodes.z.text"}),[echo]),"NODE_SOURCE_INVALID")
    print("工具参数、对象、授权、示例及额外切换通过",counts,"模型",len(model.requests),"工具实收",len(mcp.calls))

"""提交前校验节点来源，验证草稿、动态对象、可选字段和实际 JSON 数组路径。"""
import copy
import sys
import uuid
from tests.support.runtime_support import Runtime, Mock

def node(key, kind, config):
    return {"id": key, "type": kind, "name": key, "x": 0, "y": 0, "config": config}

def graph(nodes):
    return {"version": 1, "name": "来源字段验收", "nodes": nodes,
            "edges": [{"id": "e"+str(i),"from": a["id"], "port": "yes" if a["type"]=="branch" else "next", "to": b["id"]}
                      for i,(a,b) in enumerate(zip(nodes,nodes[1:]))]}

def exercise(binary):
    provider=Mock()
    provider.text='{"明细":[{"amount":50}],"dynamic":{"free":{"nested":"ok"}}}'
    rt=Runtime(binary,provider)
    rt.extra_env["MODEL_UI_ACCEPTANCE_PROBES"]="1"
    rt.start()
    failures=0
    def reject(g,owner,end,ref):
        nonlocal failures
        before=len(provider.posts)
        status,body=rt.submit({"graph":g,"input":"退款"})
        assert status==422,(status,body)
        error=body["error"]
        assert error["code"]=="NODE_SOURCE_INVALID" and error["nodeId"]==owner,error
        assert error["path"].endswith(".config."+end) and error["reference"]==ref,error
        assert len(provider.posts)==before
        failures+=1

    closed={"type":"object","properties":{"amount":{"type":"integer"}}, "required":[],"additionalProperties":False}
    schema={"type":"object","properties":{"明细":{"type":"array","items":closed},
                                          "dynamic":{"type":"object","properties":{},"additionalProperties":True}},
            "required":[],"additionalProperties":False}
    # 默认输入、节点标题、说明中出现同样的字符不会产生引用。
    seed=node("s","start",{"sample":"{{nodes.unknown.any}}"})
    cfg={"modelId":"deepseek/deepseek-flash","format":"structured","instruction":"参考 {{nodes.s.question}}",
         "template":"示例文字 nodes.unknown.example","outputSchema":schema}
    m=node("llm-A","llm",cfg)
    mid=node("middle","prompt",{"template":"{{text}}"})
    end=node("z","end",{"template":"{{nodes.llm-A.structured.明细.0.amount}} · {{nodes.llm-A.structured.dynamic.free.nested}}"})
    try:
        ok=rt.wait(rt.create({"graph":graph([seed,m,mid,end]),"input":"退款"}))
        assert ok["outputs"] and ok["outputs"][0]["text"]=="50 · ok",(ok.get("error"),ok["run"],ok["nodes"])
        # 存在性与数组长度只能在运行时判断。可选字段本身可在提交时引用。
        optional=copy.deepcopy(m)
        optional["config"]["outputSchema"]["properties"]["optional"]={"type":"boolean"}
        g=graph([seed,optional,node("z","end",{"template":"{{nodes.llm-A.structured.optional}}"})])
        status,reply=rt.submit({"graph":g,"input":"optional"})
        assert status==202 and rt.wait(reply["runId"])["error"]["code"]=="TEMPLATE_FIELD_MISSING"

        for ref in ["nodes.llm-A.structured.明细.0.removed","nodes.llm-A.structured.明细.amount",
                    "nodes.llm-A.structured.明细.9999999999999.amount","nodes.llm-A.structured.明细.0.amount.more",
                    "nodes.llm-A.structured.removed","nodes.z.text","nodes.missing.text","nodes.llm-A.structured..bad"]:
            g=graph([seed,m,mid,node("z","end",{"template":"读取 {{ "+ref+" }}"})])
            reject(g,"z","template",ref)
        ref="nodes.z.text"
        for kind,field in [("llm","instruction"),("llm","template"),("branch","field"),("variable","value"),("human","message"),
                           ("knowledge","query"),("text","source"),("tool","argument")]:
            g=graph([seed,node("consumer",kind,{field: ref if kind=="branch" else "{{"+ref+"}}"}),end])
            reject(g,"consumer",field,ref)
        for kind in ["api","function"]:
            g=graph([seed,node("consume",kind,{"bindings":{"value":{"source":"variable","path":ref}}}),end])
            reject(g,"consume","bindings.value.path",ref)
        # 对无共同执行路径的兄弟节点和从起点不可达的前序支路也做验证。
        peer=node("peer","prompt",{})
        ref="nodes.peer.text"
        stray=graph([seed,node("consume","prompt",{"template":"{{"+ref+"}}"}),node("z","end",{})])
        stray["nodes"].append(peer)
        stray["edges"].append({"id":"sibling","from":"s","to":"peer","port":"next"})
        reject(stray,"consume","template",ref)
        stray["edges"][-1]={"id":"orphan","from":"peer","to":"consume","port":"next"}
        reject(stray,"consume","template",ref)
        status,saved=rt.api("POST","/workflows",{"graph":stray},str(uuid.uuid4()))
        assert status==201 and saved["graph"]["nodes"][1]["config"]["template"]=="{{nodes.peer.text}}"

        endpoint={"name":"健康接口","method":"GET","url":rt.origin+"/api/model-ui/v1/health",
                  "inputs":[{"name":"note","in":"query","target":"note","type":"string","required":True}],"outputs":[]}
        status,asset=rt.api("POST","/http-apis",{"definition":endpoint})
        assert status==201
        cfg={"apiId":asset["id"],"bindings":{"note":{"source":"literal","value":"{{nodes.noSuchNode.ignored}}"}}}
        g=graph([seed,node("a","api",cfg),node("z","end",{"template":"ok"})])
        assert rt.wait(rt.create({"graph":g,"input":"literal"}))["outputs"][0]["text"]=="ok"
        print(f"来源校验通过。{failures} 种非法引用在提交阶段被定位；合法中文、跨步、数组、开放对象及字面量均通过；未连接草稿可保存。")
    finally:
        rt.close();provider.close()

if __name__=="__main__":
    exercise(sys.argv[1])

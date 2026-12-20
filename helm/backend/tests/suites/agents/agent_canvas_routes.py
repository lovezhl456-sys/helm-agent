"""用只含资源 ID 的配置建图，验证画布修改、重新绑定与已有主图的兼容性。"""
from copy import deepcopy
import json
from tests.support.identity import uid
from tests.support.agent_workspace import Models, graph, prepare_encoder
from tests.suites.agents.agent_tool_policy import run as check_tool_policy
from tests.support.runtime_support import Runtime


def main():
    model = Models()
    rt = Runtime("deploy/java-test-service.sh", model)
    prepare_encoder(rt)

    def api(method, path, body=None, status=200, key=None):
        code, result = rt.api(method, path, body, key)
        assert code == status, (path, code, result)
        return result

    try:
        rt.start()
        lib = api("POST", "/knowledge-bases", {"name":"样例库"}, 201)
        for tag in ("配送","退款"):
            lib = api("GET","/knowledge-bases/"+lib["id"])
            api("POST","/knowledge-bases/"+lib["id"]+"/faqs",
                {"revision":lib["revision"],"question":"订单","answer":tag,"tags":[tag]},201)
        order, review = [api("POST","/workflows",{"graph":graph(n,n)},201,uid()) for n in ("查询订单","人工复核")]
        bindings={"name":"画布测试","persona":"结合本轮资料回答","libraries":[lib["id"]],
                  "flows":[{"workflowId":order["id"]},{"workflowId":review["id"]}]}
        a=api("POST","/agents",{"id":uid(),"config":bindings},201)
        ap="/agents/"+a["id"]
        wf="/workflows/"+a["workflowId"]
        session=api("POST",ap+"/sessions",{"id":uid()},201)

        def run(message, expected):
            rid=api("POST",ap+"/sessions/"+session["id"]+"/turns",{"id":uid(),"message":message},202)["runId"]
            result=rt.wait(rid)
            assert result["run"]["status"]=="succeeded",result.get("error")
            assert rt.node(rid,"join")["routing"]["kind"]==expected
            return rid

        head=api("GET",wf)
        g=deepcopy(head["graph"])
        target={n["config"]["origin"]["workflowId"]:n["id"] for n in g["nodes"] if n["type"]=="flowInput"}
        intent=next(e for e in g["edges"] if e["to"]==target[order["id"]] and e.get("route",{}).get("kind")=="intent")
        previous=intent["route"]["intent"]
        # 模拟升级前图中的已展开候选数组，再验证新边会进入本轮真实模型请求。
        system=next(n["config"] for n in g["nodes"] if n["id"]=="intent")
        system["instruction"]=system["instruction"].replace("$AGENT_INTENTS",json.dumps([{"id":previous}]))
        intent["route"].update(intent="order_v2",description="订单进度",priority=30)
        g["edges"].append({"id":"manual-review","from":"join","port":"next","to":target[review["id"]],
                           "route":{"kind":"rule","field":"question","op":"contains","value":"VIP","priority":95}})
        next(n for n in g["nodes"] if n["id"]=="recall")["config"]["contentTags"]=["退款"]
        authored=api("PUT",wf,{"revision":head["revision"],"graph":g})
        model.intent="order_v2"
        rule=run("VIP 订单","rule")
        found=run("订单进度","intent")
        assert rt.snap(found)["run"]["workflowRevision"]==authored["revision"]
        prompt=rt.node(found,"intent")["modelCall"]["request"]["messages"][0]["content"]
        assert "order_v2" in prompt and "订单进度" in prompt and previous not in prompt
        assert [h["tags"] for h in rt.node(found,"recall")["output"]["hits"]]==[["退款"]]
        assert model.posts[-1]["messages"][-1]["role"]=="user"
        model.intent="other";run("其他","default")

        add=api("POST","/workflows",{"graph":graph("新业务","新的输出")},201,uid())
        edited={**bindings,"persona":"新的称谓","flows":bindings["flows"]+[{"workflowId":add["id"]}]}
        saved=api("PUT",ap,{"revision":a["revision"],"config":edited})
        live=api("GET",wf)["graph"]
        assert next(e for e in live["edges"] if e["id"]==intent["id"])["route"]==intent["route"]
        assert any(e["id"]=="manual-review" for e in live["edges"])
        assert next(n for n in live["nodes"] if n["id"]=="recall")["config"]["contentTags"]==["退款"]
        assert len([n for n in live["nodes"] if n["type"]=="flowInput"])==3
        priorities=[edge["route"]["priority"] for edge in live["edges"] if edge.get("route",{}).get("kind")=="intent"]
        assert len(priorities)==len(set(priorities))==3
        same=api("PUT",ap,{"revision":a["revision"],"config":edited})
        assert same["workflowRevision"]==saved["workflowRevision"]
        before=deepcopy(rt.snap(rule))
        edited["flows"]=[{"workflowId":order["id"]}];edited["libraries"]=[]
        api("PUT",ap,{"revision":saved["revision"],"config":edited})
        remain=api("GET",wf)["graph"]
        assert all(e["id"]!="manual-review" for e in remain["edges"])
        assert next(n for n in remain["nodes"] if n["id"]=="recall")["config"]["libraries"]==[]
        model.intent="order_v2";run("VIP 订单","intent")
        assert rt.snap(rule)==before and api("GET","/workflows/"+review["id"])["graph"]==review["graph"]
        # 引用其他真实库的手工草稿不会越过 Agent 选定的范围。
        h=api("GET",wf);unbound=h["graph"]
        next(n for n in unbound["nodes"] if n["id"]=="recall")["config"]["libraries"]=[lib["id"]]
        api("PUT",wf,{"revision":h["revision"],"graph":unbound})
        refused=api("POST",ap+"/sessions/"+session["id"]+"/turns",{"id":uid(),"message":"查询"},422)
        assert lib["id"] in refused["error"]["message"]
        print("通过：画布条件即时执行、旧图意图候选重算、标签、资源增减、优先级、绑定范围、幂等保存、来源工作流和历史回放。")
    finally:
        rt.close()
        model.close()

if __name__=="__main__":
    main()
    check_tool_policy()

"""R07/R08。通过真实 HTTP 端点校验首次登记、依赖失效、草稿快照与回归。"""
from tests.paths import BROWSER
import argparse
from http.server import ThreadingHTTPServer
import subprocess
import threading
from contextlib import nullcontext
from tests.support.mysql_support import temporary_mysql
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.desktop.quality_browser_fixture import Hub
from tests.support.quality.knowledge import asset, library
from tests.support.quality.standards import publish, policy
from tests.support.quality.repairs import create, until
from tests.support.quality.experiments import approve
from tests.support.release.draft import envelope


def dependencies():
    with Lab(seed=False) as lab:
        tools=[dict(name="check_refund",description="查询订单状态",inputSchema=dict(type="object",properties={}))]
        definition=dict(name="退款查单服务",endpoint=lab.model.url+"/mcp",tools=tools)
        server=asset(lab,"POST","/mcp/servers",definition)
        cfg=dict(tools=[server["id"]+"/check_refund"])
        live=lab.agent=lab.new_agent(dict(name="已登记",**cfg))
        waiting=lab.new_agent(dict(name="未登记",**cfg))
        stable=lab.register(live)
        path="/agents/"+waiting+"/releases"
        previous=envelope(lab.call("GET",path))
        tools[0]["name"]="query_refund"
        asset(lab,"PUT","/mcp/servers/"+server["id"],dict(revision=server["revision"],**definition))
        def denied(target,body,node):
            preview=lab.call("GET",target)
            assert not preview.get("stableReleaseId") and not preview.get("dependencyDigest")
            assert preview["draftError"]["nodeId"]==node,preview
            error=lab.call("POST",target,dict(body,reason="已失效，不得登记"),422)["error"]
            assert error["nodeId"]==node and error["code"]=="DEPENDENCY_MISSING",error
            assert not lab.call("GET",target)["items"]
        denied(path,previous,"answer")
        live_state=lab.call("GET","/agents/"+live+"/releases")
        assert live_state["stableReleaseId"]==stable and live_state["draftError"]["nodeId"]=="answer"
        turn=lab.turn(agentId=live)
        assert lab.wait(turn["runId"])["request"]["status"]=="succeeded"
        lib,kb,_=library(lab,"即将删除的库","请核对申请编号。")
        agent=lab.new_agent(dict(name="知识草稿",libraries=[lib]))
        path="/agents/"+agent+"/releases"
        previous=envelope(lab.call("GET",path))
        state=asset(lab,"GET",kb)
        removed=asset(lab,"DELETE",kb,dict(revision=state["revision"]))
        assert removed["deleted"]
        denied(path,previous,"recall")
        print("R07 工具改名、草稿绑定库删除均阻止登记，既有固定版仍能运行。")


def edit(lab):
    a=lab.agent=lab.new_agent(dict(name="账单客服",persona="旧人设。"))
    lab.release=lab.register(a)
    ap="/agents/"+a
    old=asset(lab,"GET",ap)
    lib,kb,_=library(lab,"草稿绑定的知识库","内容甲")
    new=asset(lab,"PUT",ap,dict(revision=old["revision"],config=dict(old["config"],libraries=[lib],persona="改版人设。")))
    wp="/workflows/"+new["workflowId"]
    wf=asset(lab,"GET",wp)
    answer=next(n for n in wf["graph"]["nodes"] if n["id"]=="answer")
    answer["config"]["instruction"]="新画布指令。"
    asset(lab,"PUT",wp,dict(graph=wf["graph"],revision=wf["revision"]))
    lab.model.answers["新画布指令"]="新画布结果"
    lab.model.answers["旧人设"]="旧发布结果"
    return ap,lib,new


def draft():
    with Lab(seed=False) as lab:
        ap,lib,new=edit(lab)
        pub=ap+"/releases"
        endpoint=ap+"/draft-candidates"
        session=asset(lab,"POST",ap+"/sessions",dict(id=uid()))
        dry=asset(lab,"POST",ap+"/sessions/"+session["id"]+"/turns",dict(id=uid(),message="退款"),(202,))
        assert lab.rt.wait(dry["runId"])["outputs"][0]["text"]=="新画布结果"
        online=lab.wait(lab.turn("退款")["runId"])["request"]
        assert online["outputs"][0]["text"]=="旧发布结果"
        preview=lab.call("GET",pub)
        assert preview["workflowRevision"]==3 and len(preview["draftChanges"])>=2
        body=dict(envelope(preview),reason="核对新提示及知识绑定",baseReleaseId=lab.release)
        assert lab.call("POST",pub,body,409)["error"]["code"]=="BASELINE_EXISTS"
        lab.call("POST",endpoint,dict(body,baseReleaseId=uid()),409)
        lab.call("POST",endpoint,dict(body,dependencyDigest="过期"),409)
        key=uid()
        first=lab.call("POST",endpoint,body,201,key)
        assert first==lab.call("POST",endpoint,body,201,key)
        assert first==lab.call("POST",endpoint,body,201)
        lab.call("POST",endpoint,dict(body,reason="不同正文"),409,key)
        cid=first["candidateId"]
        cand=lab.call("GET","/candidates/"+cid)
        assert cand["sourceKind"]=="draft" and cand["baseReleaseId"]==lab.release
        assert {v["nodeId"] for v in cand["changes"] if v.get("nodeId")} >= {"answer","recall"}
        def frozen():
            return lab.call("GET",pub+"?releaseId="+first["releaseId"])["items"][0]
        record=frozen()
        assert record["workflowRevision"]==3 and not record["stable"]
        assert record["config"]["persona"]=="改版人设。"
        configs={n["id"]:n["config"] for n in record["graph"]["nodes"]}
        assert configs["recall"]["libraries"]==[lib] and configs["answer"]["instruction"]=="新画布指令。"
        choices=lab.call("GET","/repairs?selection=1&agentId="+lab.agent)["items"]
        assert [c["candidateId"] for c in choices]==[cid]
        current=asset(lab,"GET",ap)
        # 人设和画布指令同时改写要继续报冲突，不能用覆盖画布的方式通过测试。
        conflict=asset(lab,"PUT",ap,dict(revision=current["revision"],config=dict(current["config"],persona="之后修改的草稿。")),(409,))
        assert conflict["error"]["code"]=="AGENT_CANVAS_MERGE_CONFLICT"
        wp="/workflows/"+new["workflowId"]
        next_draft=asset(lab,"GET",wp)
        next(n for n in next_draft["graph"]["nodes"] if n["id"]=="answer")["config"]["instruction"]="后续编辑。"
        asset(lab,"PUT",wp,dict(revision=next_draft["revision"],graph=next_draft["graph"]))
        lab.call("POST",endpoint,body,409)
        assert frozen()["graph"]==record["graph"] and frozen()["manifestDigest"]==first["manifestDigest"]
        publish(lab)
        policy(lab,repairMode="auto",gates=[dict(itemId="refund",mode="must")])
        lab.model.answers["回归评测"]={"scores":[dict(itemId="refund",status="pass",reason="已核实回复。")]}
        task=lab.call("POST",ap+"/replays",dict(candidateId=cid,baselineReleaseId=lab.release,
                    cases=[{"runId":online["runId"]}],selectedNodes=[]))
        batch=until(lab,"/replays/"+task["batchId"],{"completed"})
        gate=lab.call("GET","/gates/"+batch["gateId"])
        assert gate["decision"]=="pass" and all(x["covered"] for x in gate["changeCoverage"]),gate.get("changeCoverage")
        assert {x["nodePath"][0] for x in batch["selectedNodes"]} >= {"answer","recall"}
        assert lab.call("GET",pub)["stableReleaseId"]==lab.release
        # 保留原来的补丁模式，修复应从现网基线派生。
        repair=create(lab,dict(objectKind="prompt",nodeId="answer",fieldPath="instruction",after="新画布指令。"))
        done=until(lab,"/repairs/"+repair["repairId"],{"completed"})
        patch=lab.call("GET","/candidates/"+done["candidateId"])
        patched=lab.call("GET",pub+"?releaseId="+patch["releaseId"])["items"][0]
        assert patched["config"]["persona"]=="旧人设。" and patched["workflowRevision"]==1
        lab.rt.end();lab.rt.start()
        assert frozen()["config"]==record["config"] and lab.call("GET",pub)["stableReleaseId"]==lab.release
        # 仅在 Lab 的模拟决策实例升稳。新修复须使用刚生效的 r3，不得串用 r1 人设、r4 指令或旧来源。
        experiment=lab.call("POST",ap+"/experiments",dict(candidateId=cid,baselineReleaseId=lab.release,
            gateId=gate["gateId"],routingMode="user_hash",stages=[dict(targetBps=10000)]),201)
        assert approve(lab,experiment["experimentId"])["status"]=="applied"
        lab.release=lab.call("GET",pub)["stableReleaseId"]
        assert lab.release==record["releaseId"] and frozen()["sourceKind"]=="draft"
        assert lab.wait(lab.turn("复核退款")["runId"])["request"]["releaseId"]==lab.release
        follow=create(lab,dict(objectKind="prompt",nodeId="answer",fieldPath="instruction",after="升稳后的修复。"))
        task=until(lab,"/repairs/"+follow["repairId"],{"completed"})
        next_patch=lab.call("GET","/candidates/"+task["candidateId"])
        release=lab.call("GET",pub+"?releaseId="+next_patch["releaseId"])["items"][0]
        for item in (next_patch,release):
            assert item["sourceKind"]=="repair" and item["baseReleaseId"]==lab.release
            assert item["candidateId"]==task["candidateId"]!=cid and item["repairId"]==follow["repairId"]
        assert release["workflowRevision"]==3 and release["config"]==record["config"]
        assert next(n for n in release["graph"]["nodes"] if n["id"]=="answer")["config"]["instruction"]=="升稳后的修复。"
        assert frozen()["graph"]==record["graph"] and frozen()["candidateId"]==cid and frozen()["stable"]
        print("R08 草稿 r3 完整冻结，r4 不污染候选。升稳前后修复各自继承正确的基线和配置，创建来源独立。")


def browser():
    with Lab(seed=False) as lab, ThreadingHTTPServer(("127.0.0.1",0),Hub) as hub:
        ap,lib,_=edit(lab)
        publish(lab)
        policy(lab,repairMode="confirm",gates=[dict(itemId="refund",mode="must")])
        lab.model.answers["回归评测"]={"scores":[dict(itemId="refund",status="pass",reason="答复已核对")]}
        lab.wait(lab.turn("退款")["runId"])
        hub.rt=lab.rt
        hub.meta=dict(origin=f"http://127.0.0.1:{hub.server_port}",fixture="phase1-draft",agent=lab.agent)
        worker=threading.Thread(target=hub.serve_forever,daemon=True)
        worker.start()
        try:
            subprocess.run(["node","operations/browser_phase1_draft.cjs",hub.meta["origin"],lab.agent],
                cwd=BROWSER,check=True,timeout=120)
            result=lab.call("GET",ap+"/releases")
            assert result["stableReleaseId"]==lab.release and len(result["items"])==2
        finally:
            hub.shutdown()
            worker.join(5)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--mysql",action="store_true")
    parser.add_argument("--browser",action="store_true")
    parser.add_argument("--only-browser",action="store_true")
    args=parser.parse_args()
    with temporary_mysql() if args.mysql else nullcontext():
        if not args.only_browser:
            dependencies()
            draft()
        if args.browser or args.only_browser:
            browser()

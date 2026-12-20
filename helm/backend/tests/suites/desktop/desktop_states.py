"""010 桌面状态夹具。所有运行使用独立数据目录和本机替身。"""
import argparse
import contextlib
import json
import signal
import sys
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer
from urllib.parse import urlencode

from tests.support.workflow import check_api
from tests.support.agent_workspace import graph
from tests.support.desktop.journey import JourneyHub
from tests.support.desktop.payments import Payments
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.experiments import setup_write
from tests.support.runtime_support import human_graph, request_of, await_value


def prepare(lab,payments):
    rt = lab.rt
    def api(*args):
        return check_api(lab,*args)
    setup_write(lab)
    lab.model.hold_write.clear()
    try:
        unknown = lab.turn("只办一笔")["runId"]
        await_value(lambda:len(lab.model.writes),lambda n:n==1)
        rt.end(crash=True)
    finally:
        lab.model.hold_write.set()
    rt.start()
    assert lab.wait(unknown)["request"]["error"]["code"]=="API_OUTCOME_UNKNOWN"
    exampleUrl=payments.url+"/practice/model-ui/examples/orders/A1024.json"
    fixture=api("POST","/http-apis",dict(id=uid(),definition=dict(name="隔离订单",url=exampleUrl,
        method="GET",auth={"mode":"none"},inputs=[],outputs=[dict(name="status",type="string",path="status")])),201)
    sample=graph("核对订单状态","{{apiResult.status}}")
    sample["nodes"].append(dict(id="example",type="api",name="核对状态",x=130,y=10,config=dict(apiId=fixture["id"],bindings={})))
    sample["edges"]=[{"id":a+"_"+b,"from":a,"to":b,"port":"next"} for a,b in [("in","example"),("example","out")]]
    sample=api("POST","/workflows",dict(graph=sample),201,uid())
    lab.agent=lab.new_agent(dict(name="样例数据验证",flows=[dict(workflowId=sample["id"],intent="refund",description="查单",priority=10)]))
    lab.release=lab.register(lab.agent)
    lab.model.intent="refund"
    sampleRun=lab.turn("查订单 A1024")["runId"]
    evidence=lab.wait(sampleRun)
    assert evidence["request"].get("exampleOrder") and any(c["type"]=="llm" for c in evidence["calls"])
    assert api("GET","/request-logs/"+sampleRun)["request"]["exampleOrder"] is True
    assert payments.reads==["A1024"]
    source=api("POST","/workflows",dict(graph=graph("查单服务","当前进度")),201,uid())
    other=api("POST","/workflows",dict(graph=graph("复核服务","需要复核")),201,uid())
    aid=lab.new_agent(dict(name="客服场景核对",flows=[
        dict(workflowId=source["id"],intent="refund",description="退款查询",priority=20),
        dict(workflowId=other["id"],intent="review",description="人工复核",priority=70,
             rule=dict(kind="rule",field="question",op="contains",value="VIP",priority=100))]))
    base=f"/agents/{aid}/sessions"
    session=api("POST",base,dict(id=uid()),201)
    lab.model.reply="账号支持组 · "+"请先核实具体的退款申请。"*40
    routes={}
    for question,intent,selected in [("订单退款","refund","intent"),("VIP 订单退款","refund","rule"),("你好","other","default")]:
        lab.model.intent=intent
        run=api("POST",base+"/"+session["id"]+"/turns",dict(id=uid(),message=question),202)["runId"]
        result=rt.wait(run)
        assert result["run"]["status"]=="succeeded",result.get("error")
        decision=rt.node(run,"join")["routing"]
        assert decision["kind"]==selected
        if selected=="rule":
            assert decision["checked"][0]["condition"]["priority"]==100
            assert any(e["kind"]=="intent" and e["priority"]==20 for e in decision["unchecked"])
        routes[selected]=run
    # 回放用例外另留一个手工流程副本，供面板打开后核对草稿位置。
    dialogAgent=lab.new_agent(dict(name="调试草稿",flows=[dict(workflowId=source["id"],intent="refund",description="查询",priority=10)]))
    waiting=rt.create(human_graph())
    rt.wait(waiting,{"waiting_approval"})
    cancelled=rt.create(human_graph())
    rt.wait(cancelled,{"waiting_approval"})
    api("POST","/runs/"+cancelled+"/cancel",{})
    assert rt.wait(cancelled)["run"]["status"]=="cancelled"
    bp=request_of()
    bp["graph"]["edges"][0]["breakpoint"]={"mode":"always"}
    rid=rt.create(bp)
    await_value(lambda:rt.snap(rid),lambda v:bool(v["pendingBreakpoint"]))
    assert api("GET","/request-logs/"+rid)["request"]["pendingBreakpoint"]["edgeId"]==bp["graph"]["edges"][0]["id"]
    day=datetime.now().astimezone().replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=1)
    start=int(day.timestamp()*1000)
    end=int((day+timedelta(days=1)).timestamp()*1000)
    records=[]
    for tick in (start,end-1,end):
        req=request_of();req["input"]="分日边界订单"
        key=rt.create(req);rt.wait(key)
        lab.edit("UPDATE runs SET created_ms=? WHERE id=?",(tick,key))
        records.append(key)
    found=api("GET","/request-logs?"+urlencode({"q":"分日边界","from":start,"to":end,"source":"debug"}))["items"]
    assert [r["runId"] for r in found]==records[1::-1]
    return dict(agentId=aid,sample=sampleRun,sampleAgent=lab.agent,session=session["id"],dialogAgent=dialogAgent,selected=routes,unknown=unknown,
                waiting=waiting,cancelled=cancelled,breakpoint=rid,dateHits=len(found),writes=len(lab.model.writes))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--jar")
    parser.add_argument("--port",type=int,default=0)
    parser.add_argument("--serve",action="store_true")
    args=parser.parse_args()
    assert args.port==0 or args.port>10000
    signal.signal(signal.SIGTERM,lambda *_:sys.exit(0))
    signal.signal(signal.SIGINT,lambda *_:sys.exit(0))
    with Lab(seed=False, jar=args.jar) as lab, contextlib.closing(Payments()) as payments:
        meta=prepare(lab,payments)
        if not args.serve:
            print(json.dumps(meta,ensure_ascii=False))
            return
        with ThreadingHTTPServer(("127.0.0.1",args.port),JourneyHub) as server:
            server.rt=lab.rt
            server.lab=lab
            server.payments=payments
            origin=f"http://127.0.0.1:{server.server_port}"
            server.meta=dict(origin=origin,fixture="helm-010-states",journey=meta)
            print(origin+"/practice/model-ui/logs.html", flush=True)
            server.serve_forever()
            assert len(lab.model.writes)==1


if __name__=="__main__":
    main()

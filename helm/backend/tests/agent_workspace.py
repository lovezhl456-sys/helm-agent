"""008 端到端：固定并行闸门、路由优先级、标签过滤、模板同步和会话幂等。"""
import base64
import copy
import http.server
import json
from pathlib import Path
import sys
import threading
import time
import uuid
from runtime_support import Runtime, await_value
from authoring_fixture import AuthoringFixture

def uid():
    return str(uuid.uuid4())

class Models:
    def __init__(self):
        self.posts=[]
        self.intent="refund"
        self.gate=None
        self.intent_delay=0
        self.intent_status=200
        self.echo=False
        outer=self
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def do_POST(self):
                payload=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.posts.append(payload)
                is_intent="候选意图" in payload["messages"][0]["content"]
                if is_intent and outer.gate:
                    (outer.gate/"intent-ready").touch()
                    for _ in range(180):
                        if (outer.gate/"recall-ready").exists():break
                        time.sleep(.015)
                    else:
                        self.send_error(408);return
                if is_intent and outer.intent_delay:
                    time.sleep(outer.intent_delay)
                text=json.dumps({"intent":outer.intent}) if is_intent else "AGENT_RESULT"
                choice={"finish_reason":"stop","message":{"role":"assistant","content":text}}
                if outer.echo and payload.get("tools") and payload["messages"][-1]["role"]=="user":
                    name=payload["tools"][0]["function"]["name"]
                    choice={"finish_reason":"tool_calls","message":{"role":"assistant","content":None,"tool_calls":[{"id":"sample-call","type":"function","function":{"name":name,"arguments":json.dumps({"text":"验证绑定工具"})}}]}}
                out=json.dumps({"model":payload["model"],"id":"fixture","choices":[choice]}).encode()
                try:
                    self.send_response(outer.intent_status if is_intent else 200);self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(out)));self.end_headers();self.wfile.write(out)
                except (BrokenPipeError,ConnectionResetError):
                    pass
        self.server=http.server.ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.url="http://127.0.0.1:"+str(self.server.server_port)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
    def close(self):
        self.server.shutdown();self.server.server_close()

def prepare_encoder(rt):
    root=rt.dir/"encoder";(root/"python/bin").mkdir(parents=True);(root/"python/bin/python").symlink_to(sys.executable)
    (root/"encode.py").write_text('''import base64,json,struct,sys,time
from pathlib import Path
root=Path(__file__).parent
texts=json.load(sys.stdin)
(root/"recall-ready").touch()
if (root/"gate").exists():
 for _ in range(180):
  if (root/"intent-ready").exists(): break
  time.sleep(.015)
 else: raise RuntimeError("意图识别未并行启动")
if (root/"delay-recall").exists(): time.sleep(.45)
print(json.dumps([base64.b64encode(struct.pack("<512f",1,*([0]*511))).decode() for t in texts]))
''')
    (root/"model").mkdir();(root/"model/model.onnx").touch()
    rt.extra_env["MODEL_UI_KNOWLEDGE_RUNTIME"]=str(root)
    return root

def graph(name,result):
    return {"name":name,"version":1,"nodes":[{"id":"in","name":"输入","type":"start","x":0,"y":0,"config":{}},{"id":"out","name":"答复","type":"end","x":220,"y":0,"config":{"template":result}}],"edges":[{"id":"a","from":"in","port":"next","to":"out"}]}

def routed_business():
    child=graph("普通退款","退款办理")
    child["nodes"] += [
        {"id":"check","type":"prompt","name":"检查原问题","x":120,"y":0,"config":{"template":"{{question}}"}},
        {"id":"otherwise","type":"end","name":"其他情况","x":220,"y":120,"config":{"template":"未申请退款"}},
    ]
    child["edges"]=[
        {"id":"input","from":"in","port":"next","to":"check"},
        {"id":"refund","from":"check","port":"next","to":"out","route":{"kind":"rule","priority":10,"field":"nodes.in.question","op":"contains","value":"退款"}},
        {"id":"other","from":"check","port":"next","to":"otherwise","route":{"kind":"default"}},
    ]
    return child

def references(name,target):
    wrapper=graph(name,"{{text}}")
    wrapper["nodes"].append({"id":"call","name":"调用流程","type":"flowSlot","config":{"workflowId":target,"inputTemplate":"{{question}}"},"x":100,"y":0})
    wrapper["edges"]=[{"id":"a","from":"in","port":"next","to":"call"},{"id":"b","from":"call","port":"next","to":"out"}]
    return wrapper

def main():
    tool=AuthoringFixture();model=Models();rt=Runtime("deploy/java-test-service.sh",model);root=prepare_encoder(rt)
    def api(verb,path,body=None,code=200,key=None):
        status,data=rt.api(verb,path,body,key)
        assert status==code,(verb,path,status,data)
        return data
    try:
        rt.start()
        libs=api("POST","/knowledge-bases",{"name":"业务","tags":["售后"]},201)
        kb="/knowledge-bases/"+libs["id"]
        def revision():
            return api("GET",kb)["revision"]
        api("POST",kb+"/faqs",{"revision":revision(),"question":"退款","answer":"应命中 FAQ","tags":["退款"]},201)
        api("POST",kb+"/faqs",{"revision":revision(),"question":"退款","answer":"排除的 FAQ","tags":["物流"]},201)
        api("POST",kb+"/import",{"revision":revision(),"filename":"policy.csv","data":base64.b64encode("规则\n退款切片\n".encode()).decode(),"mapping":{"search":["规则"],"display":["规则"],"metadata":[]},"tags":["退款"]})
        hits=api("POST",kb+"/search",{"query":"退款","topK":10,"contentTags":["退款"]})["hits"]
        assert len(hits)==2 and {v["kind"] for v in hits}=={"faq","table"} and all(v["tags"]==["退款"] for v in hits)
        assert len(api("POST",kb+"/search",{"query":"退款","topK":10})["hits"])==3
        assert api("POST",kb+"/search",{"query":"退款","topK":10,"contentTags":["未知"]})["hits"]==[]
        api("POST",kb+"/faqs",{"revision":revision(),"question":"退款","answer":"无标签的 FAQ"},201)
        api("POST",kb+"/faqs",{"revision":revision(),"question":"退款","answer":"已停用的 FAQ","tags":["退款"]},201)
        inactive=next(r for r in api("GET",kb)["chunks"] if r.get("answer")=="已停用的 FAQ")
        api("PUT",kb+"/chunks/"+inactive["id"],{"revision":inactive["revision"],"question":inactive["question"],"answer":inactive["answer"],"active":False,"tags":["退款"]})
        assert len(api("POST",kb+"/search",{"query":"退款","topK":10})["hits"])==4
        assert len(api("POST",kb+"/search",{"query":"退款","topK":10,"contentTags":["物流","退款"]})["hits"])==3
        unbound=api("POST","/knowledge-bases",{"name":"同标签的其他库","tags":["售后"]},201)
        api("POST","/knowledge-bases/"+unbound["id"]+"/faqs",{"revision":unbound["revision"],"question":"退款","answer":"未绑定内容","tags":["退款"]},201)
        assert api("GET",kb)["tags"]==["售后"]
        templ=api("POST","/agents/template",{})
        flowA=api("POST","/workflows",{"graph":routed_business()},201,uid())
        flowB=api("POST","/workflows",{"graph":graph("复核","人工复核结果")},201,uid())
        cfg={"name":"验收助手","persona":"只按资料回答","opening":"会话开始","libraries":[libs["id"]],"contentTags":["退款"],"tools":[],"flows":[
          {"workflowId":flowA["id"],"intent":"refund","description":"申请退款","priority":10},
          {"workflowId":flowB["id"],"intent":"review","description":"复核","priority":20,"rule":{"kind":"rule","priority":400,"field":"question","op":"contains","value":"复核"}}]}
        aid=uid();ap="/agents/"+aid
        agent=api("POST","/agents",{"id":aid,"config":cfg},201)
        same=api("POST","/agents",{"id":aid,"config":cfg},201);assert same["workflowId"]==agent["workflowId"]
        graph0=api("GET","/workflows/"+agent["workflowId"])["graph"]
        assert not any(n["type"]=="branch" for n in graph0["nodes"])
        session=api("POST",ap+"/sessions",{"id":uid()},201);sp=ap+"/sessions/"+session["id"]
        assert session["opening"]=="会话开始" and not session["turns"] and not model.posts
        (root/"recall-ready").unlink(missing_ok=True);(root/"gate").touch();model.gate=root
        def turn(msg,kind,expectedflow=None):
            n=len(model.posts);key=uid()
            r=api("POST",sp+"/turns",{"id":key,"message":msg},202)
            again=api("POST",sp+"/turns",{"id":key,"message":msg})
            assert again["runId"]==r["runId"]
            snap=rt.wait(r["runId"])
            assert snap["run"]["status"]=="succeeded",(snap.get("error"),[(x["nodeId"],x["state"]) for x in snap["nodes"]])
            assert len(model.posts)==n+2
            assert "实际选择的路径" in model.posts[-1]["messages"][-1]["content"] and kind in model.posts[-1]["messages"][-1]["content"]
            decision=rt.node(r["runId"],"join")["routing"]
            assert decision["kind"]==kind and decision["selectedEdgeId"] in snap["takenEdges"],decision
            ran=[x for x in snap["nodes"] if x["type"]=="flowReturn" and x["state"]=="succeeded"]
            assert len(ran)==(1 if expectedflow else 0)
            if expectedflow:assert rt.node(r["runId"],ran[0]["nodeId"])["origin"]["workflowId"]==expectedflow
            assert len(rt.node(r["runId"],"recall")["output"]["hits"])==2
            return r["runId"]
        first=turn("退款需要复核","rule",flowB["id"])
        assert (root/"intent-ready").exists() and (root/"recall-ready").exists()
        (root/"gate").unlink();model.gate=None
        model.intent_delay=.45
        second=turn("想要申请退款","intent",flowA["id"])
        def finish_order(run):
            events=api("GET","/runs/"+run+"/timeline?limit=100")["items"]
            return [e["nodeId"] for e in events if e["kind"]=="node.succeeded" and e["nodeId"] in ("intent","recall")]
        assert finish_order(second)==["recall","intent"]
        assert all([m["role"] for m in req["messages"]]==["system","user","assistant","user"] for req in model.posts[-2:])
        model.intent_delay=0
        (root/"delay-recall").touch()
        reversed_order=turn("想要申请退款","intent",flowA["id"])
        assert finish_order(reversed_order)==["intent","recall"]
        (root/"delay-recall").unlink()
        child_decision=next(x for x in rt.snap(second)["nodes"] if x["nodeId"].endswith("_n_check"))
        inner=rt.node(second,child_decision["nodeId"])["routing"]
        assert inner["kind"]=="rule" and inner["checked"][0]["actual"]=="想要申请退款",inner
        model.intent="other";third=turn("你好","default")
        firstRow=api("GET",sp)["turns"][0];assert firstRow["decision"]["kind"]=="rule"
        other=api("POST","/agents",{"id":uid(),"config":{**cfg,"flows":[],"name":"另一个助手"}},201)
        api("GET","/agents/"+other["id"]+"/sessions/"+session["id"],code=404)
        new=api("POST",ap+"/sessions",{"id":uid()},201);assert new["turns"]==[]
        assert other["workflowId"]!=agent["workflowId"]
        empty=api("PUT","/agents/"+other["id"],{"revision":other["revision"],"config":{"name":"另一个助手","persona":"称呼用户为同学","opening":"欢迎同学"}})
        independent="/agents/"+other["id"]+"/sessions"
        independent+="/"+api("POST",independent,{"id":uid()},201)["id"]
        solo=api("POST",independent+"/turns",{"id":uid(),"message":"新会话"},202)["runId"]
        assert rt.wait(solo)["run"]["status"]=="succeeded"
        assert rt.node(solo,"recall")["output"]["hits"]==[]
        assert [m["role"] for m in model.posts[-1]["messages"]]==["system","user"]
        assert "称呼用户为同学" in model.posts[-1]["messages"][0]["content"] and not model.posts[-1].get("tools")
        for index in range(7):
            name="独立会话第"+str(index)+"条"
            follow=api("POST",independent+"/turns",{"id":uid(),"message":name},202)["runId"]
            assert rt.wait(follow)["run"]["status"]=="succeeded"
        msgs=model.posts[-1]["messages"]
        assert len(msgs)==14 and msgs[1]["content"]=="独立会话第0条" and "独立会话第6条" in msgs[-1]["content"],msgs
        old=rt.snap(first)
        changed=copy.deepcopy(templ["graph"])
        changed["nodes"][0]["name"]="本轮提问"
        changed["edges"].append({"id":"template-rule","from":"join","port":"next","to":"answer","route":{"kind":"rule","field":"nodes.start.question","op":"contains","value":"复核","priority":2}})
        api("PUT","/workflows/"+templ["id"],{"graph":changed,"revision":templ["revision"]})
        assert api("GET",ap)["workflowRevision"]==agent["workflowRevision"]
        sync=api("POST",ap+"/sync",{"revision":agent["revision"],"config":cfg})
        assert sync["templateRevision"]==2 and sync["workflowRevision"]==2
        retry=api("POST",ap+"/sync",{"revision":sync["revision"],"config":cfg})
        assert retry["workflowRevision"]==2 and retry["revision"]==sync["revision"]
        resent=api("POST",ap+"/sync",{"revision":agent["revision"],"config":cfg});assert resent["workflowRevision"]==2
        fourth=turn("再申请复核","rule")
        check=rt.node(fourth,"join")["routing"];assert check["selectedEdgeId"]=="template-rule" and check["checked"][0]["actual"]=="再申请复核"
        assert rt.snap(first)["graph"]==old["graph"] and api("GET","/workflows/"+flowA["id"])==flowA
        # 编辑主图后，模板同步必须先明确覆盖该修订。
        wf=api("GET","/workflows/"+agent["workflowId"])
        wf["graph"]["nodes"][0]["x"]+=10
        manual=api("PUT","/workflows/"+wf["id"],{"revision":wf["revision"],"graph":wf["graph"]})
        api("POST",ap+"/sync",{"revision":sync["revision"],"config":cfg},409)
        sync=api("POST",ap+"/sync",{"revision":sync["revision"],"config":cfg,"replaceWorkflowRevision":manual["revision"]})
        assert api("GET",ap)["appliedRevision"]==sync["workflowRevision"]
        cycle=copy.deepcopy(cfg);cycle["flows"][0]["workflowId"]=agent["workflowId"]
        api("PUT",ap,{"revision":sync["revision"],"config":cycle},422)
        assert api("GET",ap)["revision"]==sync["revision"]
        left,right=uid(),uid()
        api("POST","/workflows",{"graph":references("嵌套 A",right)},201,left)
        api("POST","/workflows",{"graph":references("嵌套 B",left)},201,right)
        cycle["flows"][0]["workflowId"]=left
        msg=api("PUT",ap,{"revision":sync["revision"],"config":cycle},422)["error"]["message"]
        assert left in msg and right in msg,msg
        invalid={**cfg,"libraries":[uid()]}
        error=api("PUT",ap,{"revision":sync["revision"],"config":invalid},400)
        assert invalid["libraries"][0] in error["error"]["message"]
        assert api("GET",ap)["workflowRevision"]==sync["workflowRevision"]
        broken=api("POST","/workflows",{"graph":graph("业务失败","{{nodes.in.vars.missing}}")},201,uid())
        badcfg={**empty["config"],"flows":[{"workflowId":broken["id"],"intent":"refund","priority":1,"description":"查退款"}]}
        api("PUT","/agents/"+other["id"],{"revision":empty["revision"],"config":badcfg})
        model.intent="refund"
        rid=api("POST",independent+"/turns",{"id":uid(),"message":"查退款"},202)["runId"]
        badrun=rt.wait(rid)
        assert badrun["run"]["status"]=="succeeded" and badrun["outputs"][0]["terminal"]
        assert badrun["outputs"][0]["degradation"]["code"]=="TEMPLATE_FIELD_MISSING"
        badnode=next(n for n in badrun["nodes"] if n["degraded"])
        assert rt.node(rid,badnode["nodeId"])["origin"]["workflowId"]==broken["id"]
        # 工具只附加在答复节点，回看不触发新的 MCP 调用。
        srv=api("POST","/mcp/servers",{"name":"验收工具","endpoint":tool.url+"/mcp","token":"test-mcp-credential","tools":[tool.echo]})
        toolcfg={**cfg,"tools":[srv["id"]+"/echo"]}
        withtool=api("PUT",ap,{"revision":sync["revision"],"config":toolcfg})
        model.echo=True
        r=api("POST",sp+"/turns",{"id":uid(),"message":"请使用已绑定工具"},202)
        result=rt.wait(r["runId"]);assert result["run"]["status"]=="succeeded",result.get("error")
        events=rt.node(r["runId"],"answer")["toolEvents"]
        assert any(e["kind"]=="mcp.succeeded" for e in events) and len(tool.calls)==1
        assert "tools" not in rt.node(r["runId"],"intent")["modelCall"]["request"]
        count=len(model.posts);api("GET",sp);rt.snap(first);rt.node(first,"join");assert len(model.posts)==count and len(tool.calls)==1
        tool.behavior="tool-error"
        err=api("POST",sp+"/turns",{"id":uid(),"message":"测试工具错误"},202)
        tool_failed=rt.wait(err["runId"])
        assert tool_failed["run"]["status"]=="succeeded" and tool_failed["outputs"][0]["terminal"]
        tool_node=rt.node(err["runId"],"answer")
        assert tool_node["output"]["degradation"]["code"]=="MCP_TOOL_ERROR" and len(tool.calls)==2
        assert tool_node["modelCall"]["status"]=="failed"
        model.intent_status=400
        key=uid();bad=api("POST",sp+"/turns",{"id":key,"message":"模型故障"},202)
        failed=rt.wait(bad["runId"])
        assert failed["run"]["status"]=="succeeded" and failed["outputs"][0]["terminal"]
        assert failed["outputs"][0]["degradation"]["nodeId"]=="intent"
        assert not any(x["state"]=="running" for x in failed["nodes"])
        assert not any(x["type"]=="flowReturn" and x["state"]=="succeeded" for x in failed["nodes"])
        model.intent_status=200;model.intent_delay=2
        for operation in ("cancel","restart"):
            before=len(model.posts);key=uid();message="并行执行中断 "+operation
            rid=api("POST",sp+"/turns",{"id":key,"message":message},202)["runId"]
            await_value(lambda:len(model.posts),lambda count:count==before+1)
            if operation=="cancel":
                api("POST","/runs/"+rid+"/cancel",{})
                assert rt.wait(rid)["run"]["status"]=="cancelled"
            else:
                rt.end(crash=True);rt.start()
                assert rt.wait(rid)["error"]["code"]=="MODEL_OUTCOME_UNKNOWN"
            assert not any(n["state"]=="running" for n in rt.snap(rid)["nodes"])
            assert api("POST",sp+"/turns",{"id":key,"message":message})["runId"]==rid and len(model.posts)==before+1
        print("008 通过：标签过滤、双闸门与两种完成顺序、规则/意图/兜底、子流程规则、上下文与幂等、模板同步与循环、业务/模型/MCP 错误、取消与中断恢复。")
    finally:
        rt.close();model.close();tool.close()
if __name__=="__main__":main()

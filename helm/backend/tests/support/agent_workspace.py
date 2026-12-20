"""隔离的意图模型和知识编码器、Agent 图与嵌套流程。"""
import http.server
import json
import sys
import threading
import time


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

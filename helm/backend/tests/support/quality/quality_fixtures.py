"""隔离的模型与退款系统，仅在测试目录和回环地址运行。"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from tests.support.runtime_support import ROOT
FIXTURE=json.loads((ROOT/'tests/fixtures/quality/refund.json').read_text())

class QualityModel:
    def __init__(self):
        self.answers={}
        self.returned_model=None
        self.posts=[]
        self.choice=None
        self.status=200
        self.instruction_status={}
        self.intent="other"
        self.reply=FIXTURE["incorrectText"]
        self.tool=False
        self.response_tool_text='测试回执'
        self.response_posts=[]
        self.writes=[]
        self.reads=[]
        self.order_index=1
        self.hold_write=threading.Event()
        self.hold_write.set()
        self.state="accepted"
        self.delay=0
        outer=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def send_json(self,d,status=200):
                data=json.dumps(d,ensure_ascii=False).encode()
                self.send_response(status)
                self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(data)))
                self.end_headers()
                try:self.wfile.write(data)
                except (ConnectionResetError,BrokenPipeError):pass
            def do_GET(self):
                outer.reads.append(self.path)
                self.send_json({'status':outer.state,'displayState':'credited','operationId':'REFUND-'+str(outer.order_index),'order':'ORDER-17','count':0})
            def do_POST(self):
                req=json.loads(self.rfile.read(int(self.headers['Content-Length'])) or b'{}')
                if self.path.rstrip('/').endswith('/responses'):
                    from tests.support.authoring_fixture import responses_round
                    outer.posts.append(req)
                    outer.response_posts.append(req)
                    if outer.delay: time.sleep(outer.delay)
                    items=req.get('input',[])
                    if 'messages' in req or not isinstance(items,list):
                        return self.send_json({'error':{'message':'invalid input'}},400)
                    system=req.get('instructions') or next((m.get('content') for m in items
                                                             if m.get('role') in ('system','developer')),'')
                    if not isinstance(system,str):system=json.dumps(system,ensure_ascii=False)
                    response=next((v for k,v in outer.answers.items() if k in system),outer.reply)
                    if callable(response):response=response(req)
                    if isinstance(response,(dict,list)):response=json.dumps(response,ensure_ascii=False)
                    continuing=any(m.get('type')=='function_call_output' for m in items)
                    calls=None
                    if outer.tool and req.get('tools') and not continuing:
                        name=req['tools'][0].get('name')
                        if not name:return self.send_json({'error':{'message':'missing tool name'}},400)
                        values=outer.response_tool_text
                        calls=[{'id':'call_q9_'+str(i),'name':name,
                                'arguments':{'text':values[i] if isinstance(values,list) else values}}
                               for i in range(int(outer.tool))]
                    return self.send_json(responses_round(req,text=None if calls else response,
                                           calls=calls,response_id='resp_q9_'+str(len(outer.response_posts))),outer.status)
                if 'messages' not in req:
                    outer.writes.append(req)
                    outer.hold_write.wait(timeout=8)
                    return self.send_json({'status':outer.state,'operationId':'REFUND-1'})
                outer.posts.append(req)
                if outer.delay: time.sleep(outer.delay)
                messages=req['messages']
                system=messages[0].get('content','')
                response=next((v for k,v in outer.answers.items() if k in system),None)
                if response is None and '候选意图' in system:
                    response={'intent':outer.intent}
                if response is None:
                    response=outer.choice if outer.choice is not None and ('response_format' in req or 'JSON' in system) else outer.reply
                if callable(response):response=response(req)
                if isinstance(response,(dict,list)):response=json.dumps(response,ensure_ascii=False)
                choice={'message':{'role':'assistant','content':response},'finish_reason':'stop'}
                if outer.tool and req.get('tools') and messages[-1]['role']=='user':
                    name=req['tools'][0]['function']['name']
                    calls=[{'id':'q9-tool-'+str(i),'type':'function','function':{'name':name,'arguments':'{"text":"测试回执"}'}}
                           for i in range(int(outer.tool))]
                    choice={'finish_reason':'tool_calls','message':{'role':'assistant','content':None,'tool_calls':calls}}
                code=next((v for k,v in outer.instruction_status.items() if k in system),outer.status)
                self.send_json({'id':'fixture-'+str(len(outer.posts)),'model':outer.returned_model or req['model'],'choices':[choice]},code)
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.url="http://127.0.0.1:"+str(self.server.server_port)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
    def close(self):
        self.server.shutdown()
        self.server.server_close()

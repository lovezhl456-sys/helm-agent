"""仅用于隔离验收的 MCP 服务和模型协议替身。"""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json,re,threading
from uuid import uuid4


def responses_round(body, *, text=None, calls=None, response_id=None, status="completed"):
    """生成无服务端会话的响应。响应项 ID 和协议中的工具调用 ID 刻意不同。"""
    output=[]
    if calls:
        output.append({"id":"rs_"+uuid4().hex,"type":"reasoning","summary":[],
                       "encrypted_content":"fixture-only-reasoning-"+uuid4().hex})
        for call in calls:
            args=call["arguments"]
            output.append({"type":"function_call","status":"completed","id":"fc_"+uuid4().hex,
                           "call_id":call["id"],"name":call["name"],
                           "arguments":args if isinstance(args,str) else json.dumps(args,ensure_ascii=False)})
    if text is not None:
        output.append({"id":"msg_"+uuid4().hex,"type":"message","role":"assistant","status":"completed",
                       "content":[{"type":"output_text","text":text,"annotations":[]}]})
    return {"id":response_id or "resp_"+uuid4().hex,"object":"response","model":body["model"],
            "status":status,"output":output,"service_tier":body.get("service_tier","default"),
            "usage":{"input_tokens":7,"output_tokens":6,"total_tokens":13}}


class AuthoringFixture:
    def __init__(self):
        outer=self
        self.rounds=[];self.methods=[];self.calls=[];self.sessions=set();self.behavior="normal"
        self.paths=[];self.responses=[]
        self.echo={"name":"echo","description":"重复输入文本","inputSchema":{"type":"object","properties":{"text":{"type":"string"}},"required":["text"]}}
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def reply(self, status, value=None, sid=None, sse=False):
                raw = b"" if value is None else json.dumps(value, ensure_ascii=False).encode()
                if sse:
                    raw = b": keepalive\r\n\r\nid: start\r\ndata:\r\n\r\nevent: message\r\ndata: " + raw + b"\r\n\r\n"

                self.send_response(status)
                # 替身每次只处理一个请求。即使 202 没有正文，也要在客户端归还连接前明确告知关闭。
                self.send_header("Connection", "close")
                self.send_header("Content-Type", "text/event-stream" if sse else "application/json")
                if sid:
                    self.send_header("Mcp-Session-Id", sid)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_DELETE(self):
                sid=self.headers.get("Mcp-Session-Id");outer.sessions.discard(sid);self.reply(200)
            def do_POST(self):
                d=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path in ("/mcp","/documents-mcp"):
                    documents=self.path=="/documents-mcp"
                    method=d["method"];outer.methods.append(method);sid=self.headers.get("Mcp-Session-Id")
                    if self.headers.get("Authorization")!="Bearer test-mcp-credential":return self.reply(401,{})
                    if method=="initialize" and outer.behavior=="retry-initialize":
                        outer.behavior="normal"
                        return self.reply(503,{})
                    if method=="initialize":
                        sid=str(uuid4());outer.sessions.add(sid);result={"protocolVersion":"2025-11-25","capabilities":{"tools":{}},"serverInfo":{"name":"Test","version":"1"}}
                    elif sid not in outer.sessions or self.headers.get("MCP-Protocol-Version")!="2025-11-25":return self.reply(400,{})
                    elif method=="notifications/initialized":return self.reply(202)
                    elif method=="tools/list":
                        if documents:
                            result={"tools":[{"name":"microsoft_docs_fetch","description":"读取隔离的测试文档","inputSchema":{"type":"object","properties":{"url":{"type":"string"}},"required":["url"]}}]}
                        else:
                            result={"tools":[outer.echo],"nextCursor":"next"} if not d["params"].get("cursor") else {"tools":[dict(outer.echo,name="upper")]}
                    elif method=="tools/call":
                        args=d["params"];outer.calls.append(args)
                        if documents:
                            valid=args["name"]=="microsoft_docs_fetch" and args["arguments"].get("url")=="https://learn.microsoft.com/en-us/training/support/mcp"
                            result={"content":[{"type":"text","text":"# 隔离验收文档标题\n示例文档正文。" if valid else "示例文档不存在"}],"isError":not valid}
                        else:
                            result={"content":[{"type":"text","text":"工具已收到 "+args["arguments"]["text"]}],"isError":outer.behavior=="tool-error"}
                    else:return self.reply(404,{})
                    return self.reply(200,{"jsonrpc":"2.0","id":d["id"],"result":result},sid if method=="initialize" else None,method=="tools/list")
                outer.rounds.append(d);outer.paths.append(self.path)
                if self.path.endswith("/responses"):
                    if not isinstance(d.get("input"),list) or not d.get("tools"):
                        return self.reply(400,{"error":{"message":"expected input and tools"}})
                    previous=[item for item in d["input"] if item.get("type")=="function_call_output"]
                    if previous and outer.behavior=="second-http-error":
                        return self.reply(503,{"error":{"message":"fixture failure after tool"}})
                    if not previous or outer.behavior in ("repeat","duplicate-call"):
                        tool=d["tools"][0]
                        if "name" not in tool:return self.reply(400,{"error":{"message":"expected flat function"}})
                        args={"text":"验收标记"}
                        if "url" in tool["parameters"].get("properties",{}):
                            question=next((p.get("content") for p in d["input"] if p.get("role")=="user"),"")
                            match=re.search(r"https?://\S+",str(question))
                            args={"url":match.group() if match else ""}
                        call_id=previous[-1]["call_id"] if previous and outer.behavior=="duplicate-call" else "call_"+uuid4().hex
                        call={"id":call_id,"name":"other" if outer.behavior=="unknown" else tool["name"],"arguments":args}
                        response=responses_round(d,calls=[call],status="incomplete" if outer.behavior=="incomplete" else "completed")
                    else:
                        text=json.loads(previous[-1]["output"])["content"][0]["text"]
                        response=responses_round(d,text=text.splitlines()[0][2:] if text.startswith("# ") else text)
                    outer.responses.append(response)
                    return self.reply(200,response)
                msgs=d["messages"];reason="stop";ident=str(uuid4())
                msg={"role":"assistant","content":"普通答复"}
                if "工作流画布设计器" in msgs[0]["content"]:
                    g={"version":1,"name":"文本复核","nodes":[{"id":"s","type":"start"},{"id":"p","type":"llm","name":"答复","config":{"template":"{{question}}"}},{"id":"z","type":"end"}],"edges":[{"id":"a","from":"s","port":"next","to":"p"},{"id":"b","from":"p","port":"next","to":"z"}]}
                    hints,_=json.JSONDecoder().raw_decode(msgs[0]["content"].split("。可用工具 ",1)[1].lstrip())
                    if hints:g["nodes"][1]["config"]["mcpTools"]=[hints[0]["name"]]
                    msg["content"]="invalid" if outer.behavior=="bad-graph" else json.dumps(g,ensure_ascii=False)
                elif "tools" in d and (msgs[-1]["role"]!="tool" or outer.behavior=="repeat"):
                    reason="tool_calls"
                    tool=d["tools"][0]["function"]
                    args={"text":"验收标记"}
                    if "url" in tool["parameters"].get("properties",{}):
                        url=re.search(r"https?://\S+",msgs[-1]["content"])
                        args={"url":url.group() if url else ""}
                    msg.update(content=None,tool_calls=[{"id":ident,"type":"function","function":{"name":"other" if outer.behavior=="unknown" else tool["name"],"arguments":json.dumps(args)}}])
                    if "/deepseek/" in self.path:msg["reasoning_content"]="test-reasoning"
                elif msgs[-1]["role"]=="tool":
                    text=json.loads(msgs[-1]["content"])["content"][0]["text"]
                    msg["content"]=text.splitlines()[0][2:] if text.startswith("# ") else text
                elif msgs[-1]["content"].startswith("会议原文：") and "事项｜负责人｜截止时间" in msgs[0]["content"]:
                    notes=msgs[-1]["content"]
                    if "林晓" in notes:msg["content"]="补齐上手指南｜林晓｜周三前\n汇总首批反馈｜客服组｜周五"
                    elif "小周" in notes:msg["content"]="整理新版报价单｜待确认｜本周五前\n回访试用客户｜小周｜待确认"
                elif msgs[-1]["content"].startswith("活动简报："):
                    brief=msgs[-1]["content"].removeprefix("活动简报：")
                    if "站内通知" in msgs[0]["content"]:msg["content"]="通知稿 · "+brief
                    elif "门店海报" in msgs[0]["content"]:msg["content"]="海报稿 · "+brief
                return self.reply(200,{"id":ident,"model":d["model"],"choices":[{"finish_reason":reason,"message":msg}],"usage":{"prompt_tokens":7,"completion_tokens":6,"total_tokens":13}})
        self.server=ThreadingHTTPServer(("127.0.0.1",0),Handler);self.url="http://127.0.0.1:"+str(self.server.server_port)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
    def close(self): self.server.shutdown();self.server.server_close()

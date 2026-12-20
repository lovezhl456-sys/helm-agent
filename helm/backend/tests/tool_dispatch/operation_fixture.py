"""用于跨运行防重测试的合成凭据、模型与出票服务，只监听本机随机端口。"""
import json
import threading
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ID = {"anyOf": [{"type": "string"}, {"type": "integer"}]}
ACTION = {"type": "object", "properties": {"requestId": ID, "quantity": {"type": "integer"}, "amount": {"type": "number"}},
          "required": ["requestId", "quantity"], "additionalProperties": False}
QUERY = {"type": "object", "properties": {"key": ID}, "required": ["key"], "additionalProperties": False}
READ = {"readOnlyHint": True}
SECRET = "不得出现在模型和运行详情的查询回执"


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class TicketServer(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def model(self, req):
        self.server.requests.append(req)
        reason = "stop"
        message = {"role": "assistant", "content": "T999" if self.server.behavior == "wrong-reply" else "T123"}
        if not req.get("tools"):
            message["content"] = encode({"ids": [arg["requestId"] for arg in self.server.arguments]})
        elif self.server.skip_primary and req["model"] == "deepseek-flash":
            message["content"] = "跳过工具的直接答复"
        elif req["messages"][-1]["role"] != "tool":
            reason = "tool_calls"
            alias = "m1_lookup" if self.server.behavior == "ask-lookup" else req["tools"][0]["function"]["name"]
            message.update(content=None, tool_calls=[
                {"id": "issue-" + str(i), "type": "function", "function": {"name": alias, "arguments": encode(arg)}}
                for i, arg in enumerate(self.server.arguments)])
            if self.server.behavior in ("precise-1", "precise-2"):
                # 直接写入小数文本，避免先在 Python 浮点中被舍入。
                call = message["tool_calls"][0]["function"]
                call["arguments"] = call["arguments"][:-1] + ',"amount":1.0000000000000000000' + self.server.behavior[-1] + "}"
        data = encode({"id": "mock-order", "model": req["model"],
                       "choices": [{"index": 0, "finish_reason": reason, "message": message}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        fixture = self.server
        rpc = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path.endswith("/chat/completions"):
            return self.model(rpc)
        behavior = fixture.behavior
        method = rpc["method"]
        if method == "initialize":
            if behavior == "handshake-error":
                return self.send_error(503)
            result = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}},
                      "serverInfo": {"name": "TicketFixture", "version": "1"}}
        elif method == "notifications/initialized":
            self.send_response(202)
            self.end_headers()
            return
        elif method == "tools/list":
            result = {"tools": [{"name": "issue", "inputSchema": ACTION},
                                {"name": "lookup", "inputSchema": QUERY, "annotations": READ}]}
        elif method == "tools/call":
            tool, args = rpc["params"]["name"], rpc["params"]["arguments"]
            if tool == "lookup":
                fixture.queries.append(args)
                if behavior == "lookup-error":
                    return self.send_error(503)
                result = {"content": [{"type": "text", "text": SECRET}], "isError": behavior == "tool-error",
                          "structuredContent": {"key": "wrong" if behavior == "wrong-key" else args["key"],
                                                "state": "waiting" if behavior == "waiting" else "issued"}}
            else:
                fixture.writes.append((tool, args))
                if behavior == "after-write" or args["requestId"] == "fail-after":
                    return self.send_error(503)
                result = {"content": [{"type": "text", "text": "T123"}], "isError": False}
        else:
            return self.send_error(400)
        if ((method == "initialize" and behavior == "pause-handshake") or
                (method == "tools/call" and behavior == "pause-call")):
            fixture.paused.set()
            if not fixture.resume.wait(20):
                return self.send_error(504)
        identity = rpc["id"] + (2 ** 64 if behavior == "overflow-id" and method == "tools/call" else 0)
        message = encode({"jsonrpc": "2.0", "id": identity, "result": result})
        sse = behavior == "duplicate-sse" and method == "tools/call"
        if method == "tools/call" and (behavior == "duplicate-json" or sse):
            message = message.replace('"isError":false', '"isError":true,"isError":false')
        data = ("data: " + message + "\n\n" if sse else message).encode()
        with suppress(BrokenPipeError, ConnectionResetError):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream" if sse else "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)


@contextmanager
def ticket_server():
    with ThreadingHTTPServer(("127.0.0.1", 0), TicketServer) as fixture:
        fixture.url, fixture.requests = f"http://127.0.0.1:{fixture.server_port}", []
        fixture.writes, fixture.queries = [], []
        fixture.arguments, fixture.behavior = [], "ok"
        fixture.skip_primary = False
        fixture.paused, fixture.resume = threading.Event(), threading.Event()
        threading.Thread(target=fixture.serve_forever, daemon=True).start()
        try:
            yield fixture
        finally:
            fixture.resume.set()
            fixture.shutdown()

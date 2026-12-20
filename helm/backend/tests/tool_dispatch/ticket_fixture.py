"""带业务状态的本地出票工具和模型回复构造函数。"""
import json
from http.server import BaseHTTPRequestHandler


AUTO = {"mode": "auto"}
REQUIRED = {"mode": "required"}
PAIR = dict(REQUIRED, batchSize=2)
TEXT = {"mode": "receipt", "valuePath": "/content/0/text"}
NUMBER = {"mode": "receipt", "valuePath": "/structuredContent/orders/0/ticket~1id",
          "statusPath": "/structuredContent/state~0code", "expectedStatus": "200"}
ORDER = {"order": {"id": "A23", "quantity": 1}}
FORGED = "未经核验的票号-X00"
SCHEMA = {
    "type": "object", "properties": {"order": {"$ref": "#/$defs/order"}}, "required": ["order"],
    "$defs": {"order": {
        "type": "object", "required": ["id", "quantity"],
        "properties": {
            "id": {"anyOf": [{"type": "string", "minLength": 3}, {"type": "integer", "minimum": 1}]},
            # 刻意让 5 同时命中两个分支，区分 oneOf 与 anyOf。
            "quantity": {"oneOf": [{"type": "integer", "minimum": 1}, {"const": 5}]},
        },
    }},
}


class TicketHandler(BaseHTTPRequestHandler):
    """分别记录收到的请求和实际出票。业务拒绝也可以是一次正常的协议响应。"""
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.server.methods.append("GET " + self.path)
        self.send_error(404)

    def issue(self, params):
        ledger = self.server
        ledger.calls.append(params)
        failed_before = ledger.behavior == "fail-second" and len(ledger.calls) == 2
        denied = ledger.behavior == "denied"
        number = 701 + len(ledger.tickets)
        if not (failed_before or denied):
            ledger.tickets.append((number, params["arguments"]))
        failed = failed_before or ledger.behavior == "fail-after-write"
        result = {"state~code": 403 if denied else 200, "orders": [{"ticket/id": number}],
                  "empty": "   ", "flag": True, "padded": " 200"}
        text = "出票失败" if failed else "申请已拒绝" if denied else f"票号 {number}"
        kind = "image" if ledger.behavior == "wrong-type" else "text"
        if ledger.behavior == "number-as-text":
            text = number
        if ledger.behavior == "array-as-object":
            result = [number]
        return {"content": [{"type": kind, "text": text}], "structuredContent": result, "isError": failed}

    def do_POST(self):
        rpc = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        method = rpc["method"]
        self.server.methods.append(method)
        if method == "initialize":
            if self.server.behavior == "handshake-error":
                return self.send_error(503)
            result = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}},
                      "serverInfo": {"name": "TicketFixture", "version": "1"}}
        elif method == "notifications/initialized":
            self.send_response(202)
            self.end_headers()
            return
        elif method == "tools/call":
            result = self.issue(rpc["params"])
            if self.server.behavior == "http-after-write":
                return self.send_error(503)
        else:
            return self.send_error(400)
        payload = json.dumps({"jsonrpc": "2.0", "id": rpc["id"], "result": result}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def say(text):
    return lambda _: ({"role": "assistant", "content": text}, "stop")


def issue(*args, name=None, start=0, pause=False):
    def reply(body):
        alias = name or body["tools"][0]["function"]["name"]
        calls = [{"id": f"ticket_{i}", "type": "function",
                  "function": {"name": alias, "arguments": json.dumps(arg)}}
                 for i, arg in enumerate(args or (ORDER,), start)]
        return {"role": "assistant", "content": None, "tool_calls": calls}, "tool_calls"
    reply.pause = pause
    return reply

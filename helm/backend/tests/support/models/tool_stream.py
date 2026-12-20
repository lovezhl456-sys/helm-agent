"""回环模型和流式分片。仅根据测试脚本返回合成响应。"""
import json
import threading
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from tests.support.authoring_fixture import AuthoringFixture, responses_round
from tests.support.runtime_support import FIXTURE_KEY, ROOT, Runtime


QWEN = ("qwen", "qwen-fixture")
DEEPSEEK = ("deepseek", "deepseek-flash")
CHAT = ("openai", "gpt-4o-mini")
RESPONSES = ("openai", "gpt-6.2-sol")
PLAIN = "请比较 2 < 3，<today> 表示今天。"
VALUES = ["订单甲", '订单乙 "附注"']
USAGE = {"prompt_tokens": 7, "completion_tokens": 6, "total_tokens": 13}
DECOY = "不得进入后续请求的样例参数"
LEAKS = {
    "legacy": "稍等。<｜tool▁calls▁begin｜><｜tool▁call▁begin｜>echo<｜tool▁sep｜>" + DECOY,
    "glm": "<arg_key>text</arg_key><arg_value>" + DECOY + "</arg_value>",
    "kimi": "<tool_call_begin><tool_call_id>" + DECOY + "</tool_call_id><|tool_call_end|>",
    "minimax": "开始。<minimax:tool_call><invoke name=\"m1_echo\">" + DECOY + "</invoke></minimax:tool_call>",
    "tool-json": json.dumps({"name": "m1_echo", "arguments": {"text": DECOY}}, ensure_ascii=False),
}


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def candidate(alias, case):
    name = "unselected" if case == "candidate-unknown" else alias
    args = {} if case == "candidate-required" else {"text": VALUES[0]}
    payload = {"name": name, "arguments": args}
    if case == "candidate-pair":
        payload = [payload, {"name": name, "arguments": {"text": VALUES[1]}}]
    return "<tool_call>" + encode(payload) + "</tool_call>"


def chat(body, case):
    """先给出完整消息及终止原因，再由 chat_stream 生成等价的分片。"""
    if callable(case):
        return case(body)
    if case in LEAKS:
        return {"role": "assistant", "content": LEAKS[case]}, "stop"
    history = body["messages"]
    if history[-1]["role"] == "tool":
        text = " / ".join(json.loads(m["content"])["content"][0]["text"]
                          for m in history if m["role"] == "tool")
        return {"role": "assistant", "content": text}, "stop"
    if not body.get("tools") or case == "plain":
        return {"role": "assistant", "content": PLAIN}, "stop"

    alias = body["tools"][0]["function"]["name"]
    if case.startswith("candidate"):
        return {"role": "assistant", "content": candidate(alias, case)}, "stop"
    text = ""
    if case in ("xml", "mirror", "conflict", "cut-xml"):
        value = VALUES[1] if case == "conflict" else VALUES[0]
        payload = encode({"name": alias, "arguments": {"text": value}})
        text = f"稍等。<tool_call>{payload}</tool_call>"
        if case == "cut-xml":
            text = text[:-5]
    if case == "dsml":
        text = ('<｜DSML｜function_calls>\n<｜DSML｜invoke name="' + alias + '">\n'
                '<｜DSML｜parameter name="text" string="true">样例</｜DSML｜parameter>\n'
                '</｜DSML｜invoke>\n</｜DSML｜function_calls>')
    if case in ("xml", "dsml", "cut-xml"):
        return {"role": "assistant", "content": text}, "stop"

    multiple = case in ("parallel", "reversed", "duplicate", "unknown", "invalid", "duplicate-key", "required", "wrong-type")
    calls = [{"id": f"call_{i}", "type": "function",
              "function": {"name": alias, "arguments": encode({"text": value})}}
             for i, value in enumerate(VALUES[:2 if multiple else 1])]
    if case == "duplicate":
        calls[1]["id"] = calls[0]["id"]
    elif case == "unknown":
        calls[1]["function"]["name"] = "unselected"
    elif case == "invalid":
        calls[1]["function"]["arguments"] = '{"text":"未闭合'
    elif case == "duplicate-key":
        calls[1]["function"]["arguments"] = '{"text":"甲","text":"乙"}'
    elif case == "required":
        calls[1]["function"]["arguments"] = '{}'
    elif case == "wrong-type":
        calls[1]["function"]["arguments"] = '{"text":42}'
    elif case == "other-args":
        calls[0]["function"]["arguments"] = encode({"text": VALUES[1]})
    elif case == "other-name":
        calls[0]["function"]["name"] = body["tools"][1]["function"]["name"]
    elif case == "reversed":
        calls.reverse()
    message = {"role": "assistant", "content": text or None, "tool_calls": calls}
    if body["model"] == DEEPSEEK[1]:
        message["reasoning_content"] = "隔离推理片段"
    return message, "length" if case == "length" else "tool_calls"


def chat_stream(message, reason, case, metadata):
    def chunk(delta, finish=None):
        return {**metadata, "object": "chat.completion.chunk",
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}

    yield chunk({"role": "assistant"})
    for field in ("reasoning_content", "content"):
        text = message.get(field)
        if text:
            # <tool_call> 和 <today> 共用前缀，同一片先送正文和 <to，后面再切断结束标签。
            split = text.index("<to") + 3 if "<to" in text else 2
            if case == "legacy":
                split = text.index("<｜tool") + 5
            for piece in (text[:split], text[split:-3], text[-3:]) if len(text) > 9 else (text[:split], text[split:]):
                yield chunk({field: piece})
    calls = message.get("tool_calls", [])
    if calls:
        initial = [
            {**call, "index": i, "function": {**call["function"], "arguments": call["function"]["arguments"][:5]}}
            for i, call in enumerate(calls)]
        if getattr(case, "repeat_index", False):
            initial.append({"index": 0, "id": calls[0]["id"], "function": {"arguments": ""}})
        yield chunk({"tool_calls": initial})
        # 完成顺序与声明顺序相反，后续空 id 不得覆盖第一次收到的编号。
        for i in reversed(range(len(calls))):
            tail = calls[i]["function"]["arguments"][5:]
            yield chunk({"tool_calls": [{"index": i, "id": "", "function": {"arguments": tail}}]})
    if case == "eof":
        return
    yield chunk({}, reason)
    yield {**metadata, "object": "chat.completion.chunk", "choices": [], "usage": USAGE}
    yield "[DONE]"


def response_stream(response, case):
    """给出增量、单项完整快照和最终快照，防止参数被追加三次。"""
    yield "response.created", {"response": dict(response, output=[], status="in_progress")}
    for i, item in enumerate(response["output"]):
        kind = item["type"]
        common = {"response_id": response["id"], "output_index": i}
        args = {**common, "item_id": item["id"]}
        start = dict(item)
        if kind == "function_call":
            start.update(arguments='{"text":"另一项"}' if case == "added-conflict" else "", status="in_progress")
        if kind == "message":
            start.update(content=[], status="in_progress")
        yield "response.output_item.added", {**common, "item": start}
        if kind == "function_call":
            raw = item["arguments"]
            for part in (raw[:4], raw[4:]):
                yield "response.function_call_arguments.delta", {**args, "delta": part}
            yield "response.function_call_arguments.done", {**args, "name": item["name"], "arguments": raw}
        if kind == "message":
            args["content_index"] = 0
            block = item["content"][0]
            yield "response.content_part.added", {**args, "part": dict(block, text="")}
            for part in (block["text"][:2], block["text"][2:]):
                yield "response.output_text.delta", {**args, "delta": part}
            yield "response.output_text.done", {**args, "text": block["text"]}
            yield "response.content_part.done", {**args, "part": block}
        yield "response.output_item.done", {**common, "item": item}
    if case == "snapshot-conflict":
        # 前一事件已确认的参数与最终快照冲突，不能从两个取值中自行挑一个执行。
        changed = dict(response["output"][-1], arguments=encode({"text": "另一项"}))
        response = dict(response, output=[*response["output"][:-1], changed])
    if case == "refusal":
        # 同轮另一条消息仅有 done，最终快照不能把明确的拒绝改写成同意。
        common = {"response_id": response["id"], "output_index": len(response["output"])}
        msg = {"id": "msg_check", "type": "message", "role": "assistant", "status": "completed",
               "content": [{"type": "output_text", "text": "已核对"}]}
        yield "response.output_item.added", {**common, "item": dict(msg, status="in_progress", content=[])}
        denied = dict(msg, content=[{"type": "refusal", "refusal": "拒绝本次请求"}])
        yield "response.output_item.done", {**common, "item": denied}
        response = dict(response, output=[*response["output"], msg])
    if case != "eof":
        yield "response." + response["status"], {"response": response}


class ModelHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        case = self.server.case
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append((self.path, body))
        if isinstance(case, tuple):
            # 分别控制主模型、备用模型或工具派发后的回复。多发请求也计入收件记录。
            index = len(self.server.requests) - self.server.mark - 1
            if index >= len(case):
                return self.send_error(400)
            case = case[index]
        if isinstance(case, str) and case.startswith("recheck-"):
            # 首次仅返回疑似正文，第二次让模型按用例确认或否认。第三次只应回填工具结果。
            attempt = len(self.server.requests) - self.server.mark
            if attempt == 1:
                case = "candidate-pair" if case == "recheck-reversed" else "candidate"
            else:
                case = case.removeprefix("recheck-")
        provider = self.path.split("/")[1]
        if self.headers.get("Authorization") != "Bearer " + FIXTURE_KEY + "-" + provider:
            return self.send_error(401)
        if isinstance(case, int):
            return self.send_error(case)
        if case == "disconnected":
            self.close_connection = True
            return
        if case == "delayed-legacy":
            self.server.paused.set()
            if not self.server.resume.wait(10):
                return
            case = "legacy"
        if self.path.endswith("/responses"):
            last = body["input"][-1]
            if case in LEAKS:
                result = responses_round(body, text=LEAKS[case])
            elif last.get("type") == "function_call_output":
                result = responses_round(body, text=json.loads(last["output"])["content"][0]["text"])
            elif case == "candidate":
                result = responses_round(body, text=candidate(body["tools"][0]["name"], case))
            else:
                call = {"id": "call_0", "name": body["tools"][0]["name"], "arguments": {"text": VALUES[0]}}
                result = responses_round(body, calls=[call])
                if case == "length":
                    result.update(status="incomplete", incomplete_details={"reason": "max_output_tokens"})
            self.server.responses.append(result)
            events = ({"type": kind, "sequence_number": n, **data}
                      for n, (kind, data) in enumerate(response_stream(result, case)))
        else:
            message, reason = chat(body, case)
            metadata = {"id": "chat-fixture", "model": body["model"]}
            result = {**metadata, "usage": USAGE,
                      "choices": [{"index": 0, "message": message, "finish_reason": reason}]}
            events = chat_stream(message, reason, case, metadata)

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8" if body["stream"] else "application/json")
        self.end_headers()
        if not body["stream"]:
            return self.wfile.write(encode(result).encode())
        with suppress(BrokenPipeError, ConnectionResetError):
            self.wfile.write(b": keep-alive\r\n\r\n")
            pause = case == "cancel" or getattr(case, "pause", False)
            for event in events:
                if pause and not self.server.paused.is_set() and event["choices"][0]["finish_reason"]:
                    self.server.paused.set()
                    if not self.server.resume.wait(10):
                        return
                if isinstance(event, dict) and "type" in event:
                    self.wfile.write(("event: " + event["type"] + "\r\n").encode())
                data = event if isinstance(event, str) else encode(event)
                self.wfile.write(("data: " + data + "\r\n\r\n").encode())


@contextmanager
def tool_lab():
    model = ThreadingHTTPServer(("127.0.0.1", 0), ModelHandler)
    model.url = f"http://127.0.0.1:{model.server_port}"
    model.requests, model.responses = [], []
    threading.Thread(target=model.serve_forever, daemon=True).start()
    mcp = AuthoringFixture()
    rt = Runtime(ROOT / "deploy/java-test-service.sh", model)
    try:
        providers = {p: {"base_url": f"{model.url}/{p}", "api_key": FIXTURE_KEY + "-" + p,
                         "models": [name], "stream_tools": p == QWEN[0], "verify_text_tools": True}
                     for p, name in (QWEN, DEEPSEEK, RESPONSES)}
        rt.write_config({"providers": providers, "default_model": "/".join(QWEN)})
        rt.start()
        yield rt, model, mcp
    finally:
        rt.close()
        mcp.close()
        model.shutdown()
        model.server_close()

"""从工作流入口验证工具轮的 SSE 和 JSON，模型和回显 MCP 都是随机回环端口。"""
import json
import threading
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from authoring_fixture import AuthoringFixture, responses_round
from runtime_support import FIXTURE_KEY, ROOT, Runtime, model_graph


QWEN = ("qwen", "qwen-fixture")
DEEPSEEK = ("deepseek", "deepseek-flash")
CHAT = ("openai", "gpt-4o-mini")
RESPONSES = ("openai", "gpt-6.2-sol")
PLAIN = "请比较 2 < 3，<today> 表示今天。"
VALUES = ["订单甲", '订单乙 "附注"']
USAGE = {"prompt_tokens": 7, "completion_tokens": 6, "total_tokens": 13}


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
            for piece in (text[:split], text[split:-3], text[-3:]) if len(text) > 9 else (text[:split], text[split:]):
                yield chunk({field: piece})
    calls = message.get("tool_calls", [])
    if calls:
        yield chunk({"tool_calls": [
            {**call, "index": i, "function": {**call["function"], "arguments": call["function"]["arguments"][:5]}}
            for i, call in enumerate(calls)]})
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
        if case.startswith("recheck-"):
            # 首次仅返回疑似正文，第二次让模型按用例确认或否认。第三次只应回填工具结果。
            attempt = len(self.server.requests) - self.server.mark
            if attempt == 1:
                case = "candidate-pair" if case == "recheck-reversed" else "candidate"
            else:
                case = case.removeprefix("recheck-")
        provider = self.path.split("/")[1]
        if self.headers.get("Authorization") != "Bearer " + FIXTURE_KEY + "-" + provider:
            return self.send_error(401)
        if self.path.endswith("/responses"):
            last = body["input"][-1]
            if last.get("type") == "function_call_output":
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
            for event in events:
                if case == "cancel" and not self.server.paused.is_set() and event["choices"][0]["finish_reason"]:
                    self.server.paused.set()
                    if not self.server.resume.wait(10):
                        return
                if isinstance(event, dict) and "type" in event:
                    self.wfile.write(("event: " + event["type"] + "\r\n").encode())
                data = event if isinstance(event, str) else encode(event)
                self.wfile.write(("data: " + data + "\r\n\r\n").encode())


def verify_recheck(sent, events, trace):
    # 新请求只能在原 system 消息末尾追加协议指令，不得回灌候选输出或把参数交给模型照抄。
    assert len(sent) >= 2 and events, trace
    original, check = sent[0][1], sent[1][1]
    key = "input" if "input" in original else "messages"
    head, *rest = original[key]
    prefix = head["content"] + "\n"
    new = check[key][0]["content"]
    assert head["role"] == "system" and new.startswith(prefix) and new[len(prefix):].strip(), trace
    assert check == {**original, key: [dict(head, content=new), *rest]}, trace
    assert not any(value in encode(check) for value in VALUES), trace
    assert events[0]["kind"] == "model.continued" and events[0]["data"]["reason"] == "toolRecheck", trace


def run():
    model = ThreadingHTTPServer(("127.0.0.1", 0), ModelHandler)
    model.url = "http://127.0.0.1:" + str(model.server_port)
    model.requests, model.responses = [], []
    model.paused, model.resume = threading.Event(), threading.Event()
    threading.Thread(target=model.serve_forever, daemon=True).start()
    mcp = AuthoringFixture()
    rt = Runtime(ROOT / "deploy/java-test-service.sh", model)
    counts = {"passed": 0, "blocked": 0, "cancelled": 0}
    try:
        rt.start()
        status, server = rt.api("POST", "/mcp/servers", {
            "name": "流式回显", "endpoint": mcp.url + "/mcp", "token": "test-mcp-credential",
            "tools": [mcp.echo, dict(mcp.echo, name="upper")]})
        assert status == 200, server
        providers = {}
        for key, name in (QWEN, DEEPSEEK, CHAT, RESPONSES):
            providers.setdefault(key, {"base_url": model.url + "/" + key, "proxy_url": None,
                                       "api_key": FIXTURE_KEY + "-" + key, "models": []})["models"].append(name)

        def exercise(target, case, *, stream=True, tools=True, error=None, verify=None):
            key, name = target
            model.case = case
            if stream is None:
                providers[key].pop("stream_tools", None)
            else:
                providers[key]["stream_tools"] = stream
            if verify is None:
                providers[key].pop("verify_text_tools", None)
            else:
                providers[key]["verify_text_tools"] = verify
            rt.write_config({"providers": providers})
            request = model_graph(key, name)
            if tools:
                request["graph"]["nodes"][1]["config"]["mcpTools"] = [server["id"] + "/echo"]
                if case == "recheck-other-name":
                    request["graph"]["nodes"][1]["config"]["mcpTools"].append(server["id"] + "/upper")
            mark, count = len(model.requests), len(mcp.calls)
            model.mark = mark
            rid = rt.create(request)
            if case == "cancel":
                # 参数已发完，但还没有 finish_reason、usage 或 [DONE]。
                try:
                    assert model.paused.wait(5) and len(mcp.calls) == count
                    assert rt.api("POST", f"/runs/{rid}/cancel", {})[0] == 200
                finally:
                    model.resume.set()
            outcome, detail = rt.wait(rid), rt.node(rid, "p")
            sent, calls = model.requests[mark:], mcp.calls[count:]
            api = "responses" if target == RESPONSES and tools else "chat/completions"
            trace = (target, case, stream, outcome["run"]["status"], detail["node"].get("error"), len(calls))
            assert sent and all(path == f"/{key}/{api}" and body["stream"] is bool(stream and tools)
                                for path, body in sent), trace
            assert "fixture-only-reasoning-" not in encode(detail)
            receipt = detail["modelCall"]
            assert receipt["request"] == sent[0][1], trace
            events = detail.get("toolEvents", [])
            recheck = case.startswith("recheck-")
            if recheck:
                verify_recheck(sent, events, trace)
                events = events[1:]
            if error or case == "cancel":
                if error:
                    assert outcome["run"]["status"] == "failed" and detail["node"]["error"]["code"] == error, trace
                    counts["blocked"] += 1
                else:
                    assert outcome["run"]["status"] == "cancelled", trace
                    counts["cancelled"] += 1
                assert not calls and not events and len(sent) == 1 + int(recheck), trace
                assert not receipt.get("responseText"), trace
                return
            assert outcome["run"]["status"] == "succeeded", trace
            values = [] if case == "plain" else VALUES if case == "parallel" else VALUES[:1]
            answer = " / ".join("工具已收到 " + v for v in values) or PLAIN
            assert outcome["outputs"][0]["text"] == detail["output"]["text"] == answer, trace
            assert receipt["usage"] == {"inputTokens": 7, "outputTokens": 6, "totalTokens": 13}, trace
            assert calls == [{"name": "echo", "arguments": {"text": v}} for v in values], trace
            assert len(sent) == (2 if calls else 1) + int(recheck), trace
            if calls:
                assert [e["kind"] for e in events] == (
                    ["mcp.started", "mcp.succeeded"] * len(calls) + ["model.continued"]), trace
                first, last = sent[0][1], sent[-1][1]
                if api == "responses":
                    original = model.responses[-2]["output"]
                    assert any(last["input"][:-1] == req["input"] + original for _, req in sent[:-1]), trace
                    returned = last["input"][-1]
                    assert returned["type"] == "function_call_output", trace
                    assert returned["call_id"] == original[-1]["call_id"] != original[-1]["id"], trace
                else:
                    assistant, *results = last["messages"][len(first["messages"]):]
                    assert "<tool_call>" not in (assistant.get("content") or ""), trace
                    assert [x["id"] for x in assistant["tool_calls"]] == [f"call_{i}" for i in range(len(calls))], trace
                    assert [r["tool_call_id"] for r in results] == [x["id"] for x in assistant["tool_calls"]], trace
                    if target == DEEPSEEK:
                        assert assistant.get("reasoning_content") == "隔离推理片段", trace
            counts["passed"] += 1

        for target in (QWEN, DEEPSEEK, CHAT, RESPONSES):
            exercise(target, "normal")
            exercise(target, "normal", stream=None)
            exercise(target, "length", error="MODEL_FINISH_REASON")
            exercise(target, "eof", error="MODEL_TOOL_PROTOCOL")
        exercise(QWEN, "parallel")
        exercise(QWEN, "mirror")
        exercise(QWEN, "plain")
        exercise(QWEN, "cancel")
        exercise(RESPONSES, "snapshot-conflict", error="MODEL_TOOL_PROTOCOL")
        exercise(RESPONSES, "added-conflict", error="MODEL_TOOL_PROTOCOL")
        exercise(RESPONSES, "refusal", error="MODEL_REFUSAL")
        exercise(RESPONSES, "plain", tools=False)
        exercise(DEEPSEEK, "dsml", error="MODEL_TOOL_CANDIDATE")
        for flag in (False, True):
            for case, code in (("xml", "MODEL_TOOL_CANDIDATE"), ("cut-xml", "MODEL_TOOL_PROTOCOL"),
                               ("conflict", "MODEL_TOOL_PROTOCOL"), ("duplicate", "MCP_CALL_INVALID"),
                               ("unknown", "MCP_NOT_SELECTED"), ("invalid", "MCP_ARGUMENTS"),
                               ("duplicate-key", "MCP_ARGUMENTS"), ("required", "MCP_ARGUMENTS"),
                               ("wrong-type", "MCP_ARGUMENTS")):
                exercise(QWEN, case, stream=flag, error=code)
        for target in (QWEN, DEEPSEEK, CHAT, RESPONSES):
            exercise(target, "recheck-normal", verify=True)
        exercise(QWEN, "recheck-normal", stream=False, verify=True)
        for case in ("other-args", "other-name", "parallel", "reversed", "plain", "candidate"):
            exercise(QWEN, "recheck-" + case, verify=True, error="MODEL_TOOL_PROTOCOL")
        for case, code in (("candidate-required", "MCP_ARGUMENTS"), ("candidate-unknown", "MCP_NOT_SELECTED"),
                           ("cut-xml", "MODEL_TOOL_PROTOCOL"), ("length", "MODEL_FINISH_REASON")):
            exercise(QWEN, case, verify=True, error=code)
        exercise(QWEN, "normal", verify=True)
        exercise(QWEN, "candidate", verify=False, error="MODEL_TOOL_CANDIDATE")
        assert not mcp.sessions
        return {**counts, "modelRequests": len(model.requests), "mcpCalls": len(mcp.calls), "scope": "loopback"}
    finally:
        try:
            rt.close()
        finally:
            model.shutdown()
            model.server_close()
            mcp.close()


if __name__ == "__main__":
    print(encode(run()))

"""供不同用例构图、核对变量和 HTTP 状态的工具。"""


def node(key, kind, config=None):
    return {"id": key, "name": key, "type": kind, "x": 0, "y": 0, "config": config or {}}


def edge(start, end, port="next"):
    return {"id": f"{start}-{port}-{end}", "from": start, "to": end, "port": port}


def scope_readback():
    nodes = [
        node("input", "start"),
        node("prior-session", "variable", {"scope": "message", "key": "priorSession", "value": "{{session.memo}}"}),
        node("prior-message", "variable", {"scope": "message", "key": "priorMessage", "value": "{{message.memo}}"}),
        node("save-session", "variable", {"scope": "session", "key": "memo", "value": "{{question}}"}),
        node("save-message", "variable", {"scope": "message", "key": "memo", "value": "{{question}}"}),
        node("copy-emotion", "variable", {"scope": "message", "key": "emotionCopy", "value": "{{system.emotion}}"}),
        node("join", "merge"),
        node("decide", "branch", {"field": "question", "operator": "equals", "match": "模拟失败"}),
        node("fail", "prompt", {"template": "{{missing.fixtureFailure}}", "onError": {"mode":"stop"}}),
        node("out", "end", {"template": "|".join([
            "{{question}}", "{{system.rewrite}}", "{{system.emotion.label}}",
            "{{message.priorSession}}", "{{message.priorMessage}}", "{{session.memo}}", "{{message.memo}}",
            "{{message.emotionCopy.label}}",
        ])}),
    ]
    edges = [edge(a, b) for a, b in [
        ("input", "prior-session"), ("prior-session", "prior-message"),
        ("prior-message", "save-session"), ("prior-message", "save-message"),
        ("save-session", "join"), ("save-message", "copy-emotion"), ("copy-emotion", "join"),
        ("join", "decide"), ("fail", "out"),
    ]] + [edge("decide", "fail", "yes"), edge("decide", "out", "no")]
    return {"version": 1, "name": "系统、会话、消息变量读取", "nodes": nodes, "edges": edges}


def check_api(lab, method, path, data=None, status=200, key=None):
    actual, response = lab.rt.api(method, path, data, key)
    assert actual == status, (method, path, actual, response)
    return response

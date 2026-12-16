"""通用前置并行、冻结发布和三类变量的端到端回归。"""
import threading

from quality_support import Lab, uid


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


def run():
    with Lab(seed=False) as lab:
        api = lambda method, path, data=None, status=200, key=None: check_api(lab, method, path, data, status, key)
        listed = api("GET", "/workflows?kind=general")["items"]
        general = {item["outputKey"]: item for item in listed}
        assert {"rewrite", "emotion"} <= set(general)
        assert not api("GET", "/workflows?kind=scenario")["items"]

        overlap = threading.Barrier(2, timeout=4)
        arrived = []
        rewrite_history = []
        concurrent = True

        def preprocess(role, result):
            def reply(request):
                messages = request["messages"]
                if role == "rewrite":
                    rewrite_history.append(messages)
                if concurrent:
                    try:
                        overlap.wait()
                        arrived.append(role)
                    except threading.BrokenBarrierError:
                        pass
                return result
            return reply

        published = {}
        for name in ("rewrite", "emotion"):
            item = general[name]
            workflow = api("GET", "/workflows/" + item["id"])
            assert workflow["graph"]["workflowType"] == "general" and workflow["graph"]["outputKey"] == name
            llm = next(n["config"] for n in workflow["graph"]["nodes"] if n["type"] == "llm")
            properties = llm.get("outputSchema", {}).get("properties", {})
            if name == "rewrite":
                result = {key: "完整问题" for key in properties} if properties else "完整问题"
            else:
                result = {"label": "anxious", "intensity": "medium", "reason": "本轮用户表示有些焦急。"}
                assert set(result) == set(properties)
            published[name] = result
            lab.model.answers[llm["instruction"].splitlines()[0]] = preprocess(name, result)

        flow = api("POST", "/workflows", {"graph": scope_readback()}, 201, uid())
        general_ids = [general["rewrite"]["id"], general["emotion"]["id"]]
        config = {
            "name": "前置与上下文验收", "persona": "回答验收问题。", "opening": "你好。",
            "preprocessors": general_ids,
            "flows": [{"workflowId": flow["id"], "intent": "scope_check", "description": "检查上下文", "priority": 10}],
        }
        lab.model.intent = "scope_check"
        lab.agent = lab.new_agent(config)
        path = "/agents/" + lab.agent

        def open_session():
            key = uid()
            api("POST", path + "/sessions", {"id": key}, 201)
            return key

        def verify(run_id, question, prior, enabled=True):
            snap = lab.rt.wait(run_id)
            assert snap["run"]["status"] == "succeeded", (snap["run"].get("error"), snap["nodes"])
            scene = next(n for n in snap["graph"]["nodes"] if n["type"] == "flowOutput" and n["config"].get("origin", {}).get("workflowId") == flow["id"])
            val = lab.rt.node(run_id, scene["id"])["output"]["text"]
            expected = [
                question, "完整问题" if enabled else "", str(published["emotion"]["label"]) if enabled else "",
                prior, "", question, question, str(published["emotion"]["label"]) if enabled else "",
            ]
            assert val.split("|") == expected, (val, expected)
            return snap

        def debug(session, question):
            return api("POST", path + "/sessions/" + session + "/turns", {"id": uid(), "message": question}, 202)["runId"]

        sid = open_session()
        first = debug(sid, "初始用户问题")
        verify(first, "初始用户问题", "")
        assert sorted(arrived) == ["emotion", "rewrite"], arrived
        verify(debug(sid, "第二轮指代"), "第二轮指代", "初始用户问题")
        assert any(m["role"] == "user" and m["content"] == "初始用户问题" for m in rewrite_history[-1])
        failure = lab.rt.wait(debug(sid, "模拟失败"))
        assert failure["run"]["status"] == "failed"
        assert failure["error"]["code"] == "TEMPLATE_FIELD_MISSING"

        lab.rt.end()
        lab.rt.start()
        verify(debug(sid, "重启后继承"), "重启后继承", "第二轮指代")
        verify(debug(open_session(), "隔离会话"), "隔离会话", "")
        assert len(arrived) == 10 and len(rewrite_history) == 5, (arrived, len(rewrite_history))

        # 冻结上线版本后关闭调试前置，线上版本仍使用已固定的工作流和同会话持久化变量。
        lab.release = lab.register(lab.agent)
        saved = api("GET", path)
        config = dict(saved["config"], preprocessors=[])
        api("PUT", path, {"revision": saved["revision"], "config": config})
        concurrent = False
        verify(debug(sid, "关闭前置"), "关闭前置", "重启后继承", enabled=False)
        concurrent = True
        online = uid()
        for question, prior in (("线上首次", ""), ("线上第二轮", "线上首次")):
            turn = lab.turn(question, session=online)
            verify(turn["runId"], question, prior)
            assert lab.wait(turn["runId"])["request"]["releaseId"] == lab.release
        assert len(arrived) == 14 and len(rewrite_history) == 7

        # 错把场景工作流用于前置必须被拒绝。
        saved = api("GET", path)
        api("PUT", path, {"revision": saved["revision"], "config": dict(saved["config"], preprocessors=[flow["id"]])}, 422)
        print("两路前置并发、会话历史、作用域合并、失败回滚与重启恢复、版本冻结与线上会话隔离通过。")


if __name__ == "__main__":
    run()

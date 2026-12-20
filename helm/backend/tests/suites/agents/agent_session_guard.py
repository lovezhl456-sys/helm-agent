"""013 调试会话的并行提交、重送、清理与恢复。仅使用临时库和模型替身。"""
import json
import threading
from concurrent.futures import ThreadPoolExecutor

from tests.support.workflow import check_api, edge, node, scope_readback
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab

DAY = 86_400_000


def setup(lab, graph):
    flow = check_api(lab, "POST", "/workflows", {"graph": graph}, 201, uid())
    lab.model.intent = "scope_check"
    lab.agent = lab.new_agent({
        "name": "会话历史复核", "persona": "回答验收问题。", "opening": "原始开场白",
        "flows": [{"workflowId": flow["id"], "intent": "scope_check", "description": "检查上下文", "priority": 10}],
    })
    return "/agents/" + lab.agent, flow["id"]


def retention():
    with Lab(seed=False) as lab:
        api = lambda *args: check_api(lab, *args)
        base, flow = setup(lab, scope_readback())
        root = base + "/sessions"

        def open_session():
            sid = uid()
            api("POST", root, {"id": sid}, 201)
            return root + "/" + sid

        def turn(path, message):
            body = {"id": uid(), "message": message}
            rid = api("POST", path + "/turns", body, 202)["runId"]
            snapshot = lab.rt.wait(rid)
            assert snapshot["run"]["status"] == "succeeded"
            output = next(n for n in snapshot["graph"]["nodes"] if n["type"] == "flowOutput"
                          and n["config"].get("origin", {}).get("workflowId") == flow)
            fields = lab.rt.node(rid, output["id"])["output"]["text"].split("|")
            return body, rid, fields[3]

        def restart():
            lab.rt.end()
            lab.rt.start()

        whole, partial, intact, empty = [open_session() for _ in range(4)]
        first, old_id, _ = turn(whole, "A1024")
        part, early_id, _ = turn(partial, "B2048")
        kept, later_id, previous = turn(partial, "保留最近记录")
        assert previous == "B2048"
        OK, intact_id, _ = turn(intact, "完整会话")
        assert api("POST", whole + "/turns", first)["runId"] == old_id
        lab.rt.end()
        lab.edit("UPDATE runs SET terminal_ms=terminal_ms-? WHERE id IN (?,?)", (8 * DAY, old_id, early_id))
        lab.rt.start()
        before = len(lab.model.posts)
        for path, msg, expected in [(whole, first, []), (partial, part, [later_id])]:
            data = api("GET", path)
            assert data.get("readOnly") is True, (path, list(data))
            assert [r["runId"] for r in data["turns"]] == expected
            for payload in (msg, dict(msg, message="篡改"), {"id": uid(), "message": "按刚才那笔办"}):
                denied = api("POST", path + "/turns", payload, 409)
                assert denied["error"]["code"] == "SESSION_HISTORY_INCOMPLETE"
                assert msg["message"] not in json.dumps(denied, ensure_ascii=False)
            assert api("POST", root, {"id": data["id"]}, 201)["readOnly"]
        assert api("POST", partial + "/turns", kept)["runId"] == later_id
        assert api("POST", intact + "/turns", OK)["runId"] == intact_id
        assert len(lab.model.posts) == before
        fresh = open_session()
        # 清理后原消息号换会话或换正文也不能重新办理。
        for path in (fresh, empty, intact):
            assert not api("GET", path)["readOnly"]
            for payload in (first, dict(part, message="另一个输入")):
                api("POST", path + "/turns", payload, 409)
        assert len(lab.model.posts) == before
        assert turn(fresh, "新问题")[2] == ""
        assert turn(intact, "正常继续")[2] == "完整会话"
        agent = api("GET", base)
        api("PUT", base, {"revision": agent["revision"], "config": dict(agent["config"], opening="更新开场白")})
        assert api("GET", whole)["opening"] == "原始开场白"
        assert api("GET", empty)["opening"] == "更新开场白"
        restart()
        assert api("GET", whole)["readOnly"]
        api("POST", whole + "/turns", first, 409)
        api("POST", fresh + "/turns", first, 409)
        assert lab.sql("SELECT count(*) FROM agent_expired_turns") == [(2,)]
        # 模拟升级前清理已发生、未曾生成消息防重记录的旧库。保留会话变量和剩余回合以复核隔离。
        lab.rt.end()
        lab.edit("DROP TABLE agent_expired_turns")
        lab.rt.start()
        assert api("GET", whole)["readOnly"] and api("GET", partial)["readOnly"]
        for path in (intact, empty, fresh):
            assert not api("GET", path)["readOnly"]
        assert lab.sql("SELECT count(*) FROM agent_scoped_sessions WHERE scope_key=?", ("debug:" + whole.split("/")[-1],)) == [(1,)]
        assert lab.sql("PRAGMA foreign_key_check") == []


def collisions():
    with Lab(seed=False) as lab:
        api = lambda *args: check_api(lab, *args)
        base, _ = setup(lab, scope_readback())
        key, sid = uid(), uid()
        path = base + "/sessions"
        api("POST", path, {"id": sid}, 201)
        path += "/" + sid + "/turns"
        body = {"id": key, "message": "首笔测试订单"}
        entered, unblock = threading.Event(), threading.Event()

        def wait_for_intent(_):
            entered.set()
            unblock.wait(timeout=5)
            return {"intent": lab.model.intent}

        lab.model.answers["候选意图"] = wait_for_intent
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda _: lab.rt.api("POST", path, body), range(2)))
        try:
            assert entered.wait(timeout=5)
            assert sorted(status for status, _ in replies) == [200, 202]
            rid = replies[0][1]["runId"]
            assert replies[1][1]["runId"] == rid
            api("POST", path, dict(body, message="换单"), 409)
            api("POST", path, dict(body, id=uid()), 409)
        finally:
            unblock.set()
        assert lab.rt.wait(rid)["run"]["status"] == "succeeded"
        assert len(lab.model.posts) == 2
        # 同渠道幂等，两个受信渠道可使用相同的会话及消息编号，各自首次受理。
        lab.release = lab.register(lab.agent)
        runs = set()
        for channel in ("service", "web"):
            accepted = lab.turn("询价", session=sid, turnId=key, channel=channel)
            current = accepted["runId"]
            assert current not in runs and current != rid
            runs.add(current)
            assert lab.wait(current)["request"]["status"] == "succeeded"
            assert lab.turn("询价", session=sid, turnId=key, channel=channel)["runId"] == current


def parallel():
    with Lab(seed=False) as lab:
        nodes = [node("input", "start"), node("join", "merge"), node("out", "end",
                 {"template": "{{session.left}}|{{session.right}}|{{session.shared}}"})]
        edges = [edge("join", "out")]
        for name in ("left", "right"):
            nodes += [
                node(name, "variable", {"scope": "session", "key": name, "value": name}),
                node(name+"2", "variable", {"scope": "session", "key": "shared", "value": name+"{{question}}"}),
                node(name+"3", "llm", {"parallelGroup": "pair", "template": "{{question}}", "instruction": "并发测试"+name})]
            edges += [edge("input",name),edge(name,name+"2"),edge(name+"2",name+"3"),edge(name+"3","join")]
        base, _ = setup(lab, {"name":"并行写入", "version":1, "nodes":nodes, "edges":edges})
        sid = uid()
        check_api(lab,"POST",base+"/sessions",{"id":sid},201)
        path = base+"/sessions/"+sid
        def run(message):
            return check_api(lab,"POST",path+"/turns",{"id":uid(),"message":message},202)["runId"]
        def stored():
            return json.loads(lab.sql("SELECT vars_json FROM agent_scoped_sessions WHERE scope_key=?",("debug:"+sid,))[0][0])
        for slower in ("left", "right"):
            both = threading.Barrier(2,timeout=4)
            release = threading.Event()
            def respond(name):
                def handle(_):
                    both.wait()
                    if name == slower:
                        release.wait(timeout=4)
                    return name
                return handle
            for side in ("left", "right"):
                lab.model.answers["并发测试"+side] = respond(side)
            rid = run(slower)
            try:
                from tests.support.runtime_support import await_value
                other = "left" if slower == "right" else "right"
                await_value(lambda:lab.rt.snap(rid),lambda s:any(n["state"]=="succeeded" and n["nodeId"].endswith("_n_"+other+"3") for n in s["nodes"]),timeout=5)
            finally:
                release.set()
            snap = lab.rt.wait(rid)
            exit_node=next(n for n in snap["graph"]["nodes"] if n["type"]=="flowOutput")
            assert lab.rt.node(rid,exit_node["id"])["output"]["text"]=="left|right|right"+slower
            assert stored()["shared"] == "right"+slower
            receipt=check_api(lab,"GET",path)["turns"][-1]["sessionWrites"]
            assert [key.split("_n_")[-1] for key in receipt["shared"]]==["left2","right2"]
        # 取消后不应提交已完成的前序写入。
        blocked, release = threading.Event(), threading.Event()
        def stop(_):
            blocked.set()
            release.wait(timeout=5)
            return "完成"
        for side in ("left", "right"):
            lab.model.answers["并发测试"+side] = stop
        rid = run("取消")
        try:
            assert blocked.wait(timeout=4)
            check_api(lab,"POST","/runs/"+rid+"/cancel",{})
        finally:
            release.set()
        assert lab.rt.wait(rid)["run"]["status"]=="cancelled"
        assert stored()["shared"]=="rightright"


if __name__ == "__main__":
    parallel()
    retention()
    collisions()
    print("013 调试历史到期、旧库隔离、重送与渠道隔离通过。")

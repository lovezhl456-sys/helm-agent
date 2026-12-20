"""R11。真实线上受理、等待跟进人和超时。仅使用 Lab 的合成请求、临时数据库和回环接收器。"""
from tests.paths import BROWSER
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, nullcontext
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
from threading import Barrier, Thread

from tests.support.workflow import edge, node
from tests.support.mysql_support import dbsql, temporary_mysql
from tests.support.execution.approvals import workflow
from tests.support.desktop.quality_browser_fixture import Hub
from tests.support.quality.quality_support import Lab
from tests.support.quality.experiments import setup_write
from tests.support.execution.capacity import online, settings, waiting
from tests.support.runtime_support import await_value, human_graph
from tests.support.team import Member, enable


def queue(user, agent=None):
    # 待办是实时状态，即使当前统计日期并未覆盖这次提问，也必须可见。
    path = "/overview?from=0&to=1" + ("&agentId="+agent if agent else "")
    data = user.call("GET", path)["waiting"]
    items = {item["runId"]: item for item in data["items"]}
    assert len(items) == data["total"] == len(data["items"])
    assert sum(i["overdue"] for i in items.values()) == data["overdue"]
    return items


def assign(user, row, action, status=200):
    command = dict(action=action, eventSeq=row["eventSeq"], revision=row["revision"])
    reply = user.call("POST", "/overview/waiting/"+row["runId"]+"/owner", command, status)
    if status == 200:
        assert reply["eventSeq"] == row["eventSeq"] and reply["revision"] == row["revision"]+1
        assert reply["owner"] == (user.principal["name"] if action == "claim" else None)
        assert reply["action"] == ("release" if action == "claim" else "claim")
    elif status == 409:
        assert reply["error"]["code"] == "WAITING_CHANGED"
    return reply


def events(rt):
    sql = "SELECT * FROM run_events ORDER BY run_id,seq"
    return dbsql(sql, rt.mydb) if getattr(rt, "mydb", None) else rt.sql(sql)


def browser(rt, mode, users, **meta):
    # 两名成员分别通过自己的会话访问同一进程。浏览器和命令行均不接触成员密钥。
    with ExitStack() as stack:
        origins = []
        for user in users:
            server = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Hub))
            origin = f"http://127.0.0.1:{server.server_port}"
            server.meta = dict(meta, origin=origin, fixture="phase1-waiting", mode=mode)
            server.rt, server.fixture_member = rt, user
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            stack.callback(thread.join, 5)
            stack.callback(server.shutdown)
            origins.append(origin)
        subprocess.run(["node", "operations/browser_phase1_waiting.cjs", *origins],
                       cwd=BROWSER, check=True, timeout=150)


def check(lab, desktop):
    rt = lab.rt
    api = setup_write(lab)
    other = lab.agent
    foreign = online(lab, "等待人工")()["runId"]
    debug = rt.create(human_graph())
    waiting(rt, foreign)
    waiting(rt, debug)
    # 两条线上路径都在审批后接真实 HTTP 写入。误放行会在回环接收器留下证据。
    routes = []
    for index, keyword in enumerate(("等待核准", "单步暂停")):
        nodes = [node("in", "start"), node("check", "human", dict(message="核对本次退款")),
                 node("pay", "api", dict(apiId=api, bindings={
                     "operationId":dict(source="literal", value="WAIT-REFUND")})),
                 node("out", "end", dict(template="{{apiResult.status}}"))]
        edges = [edge("in","check"), edge("check","pay"), edge("pay","out")]
        if index:
            edges[0]["breakpoint"] = dict(mode="always")
        routes.append(dict(workflowId=workflow(lab, nodes, edges), intent=f"wait{index}",
                           description=keyword, priority=10+index,
                           rule=dict(kind="rule", priority=90+index, field="question", op="contains", value=keyword)))
    lab.agent = lab.new_agent(dict(name="线上退款跟进", flows=routes))
    lab.release = lab.register(lab.agent)
    approval = online(lab, "等待核准 · 不在待办里展示此输入")()["runId"]
    pause = online(lab, "单步暂停")()["runId"]
    approval_id = waiting(rt, approval)
    paused = await_value(lambda: rt.snap(pause)["pendingBreakpoint"], bool)
    before = events(rt)
    count = len(lab.model.posts)
    local = Member(rt)
    rows = await_value(lambda: queue(local), lambda r: len(r)==3 and all(v["overdue"] for v in r.values()))
    assert set(rows) == {approval, pause, foreign} and debug not in rows
    assert set(queue(local, lab.agent)) == {approval, pause}
    assert rows[pause]["kind"] == "breakpoint" and rows[approval]["kind"] == "approval"
    assert "不在待办" not in json.dumps(rows, ensure_ascii=False)
    assert all(r["owner"] == "本机操作者" and r["action"] is None and r["waitingMs"] >= 1000 for r in rows.values())
    assign(local, rows[approval], "claim", 403)
    model = rt.api("GET","/health")[1]["defaultModel"]
    meta = dict(approval=approval, pause=pause, agentId=lab.agent, foreign=foreign, debug=debug)
    if desktop:
        browser(rt, "local", [None], **meta)
    print("单人模式两类线上等待均超时，自动归属，无调试混入，无额外放行。")

    boot = enable(rt)
    admin = Member(rt, boot)
    scope = dict(agents=[lab.agent], apis=[api], workflows=[r["workflowId"] for r in routes], models=[model])

    def invite(name, actions=("view", "debug"), **resources):
        invitation = admin.call("POST", "/team/members",
            dict(name=name, actions=actions, active=True, resources=dict(scope, **resources)), 201)
        user = Member(rt, invitation["accessKey"])
        user.login = invitation["accessKey"]
        return user

    viewer = invite("只读观察", ["view"])
    outside = invite("其他坐席", agents=[other])
    limited = invite("缺少接口", apis=[])
    first, second = invite("跟进甲"), invite("跟进乙")
    assert set(queue(viewer)) == {approval, pause} and not queue(limited)
    assert all(v["action"] is None for v in queue(viewer).values())
    assert approval not in queue(outside)
    initial = queue(first)[approval]
    assert initial["owner"] is None and initial["action"] == "claim"
    for unauthorized in (viewer, outside, limited):
        assign(unauthorized, initial, "claim", 403)
    assign(first, dict(initial, eventSeq=initial["eventSeq"]+1), "claim", 409)
    race = Barrier(2)

    def claim(user):
        race.wait(10)
        body = dict(action="claim", revision=initial["revision"], eventSeq=initial["eventSeq"])
        code, _, raw = rt.raw("POST", "/overview/waiting/"+approval+"/owner", json.dumps(body).encode(),
                              dict(Origin=rt.origin, Cookie=user.cookie, **{"Content-Type":"application/json"}))
        return code, json.loads(raw)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(claim, (first, second)))
    assert sorted(code for code, _ in results) == [200,409], results
    winner, loser = (first, second) if results[0][0] == 200 else (second, first)
    claimed = queue(winner)[approval]
    assert claimed["owner"] == winner.principal["name"] and claimed["action"] == "release"
    assert claimed["revision"] == initial["revision"]+1 and queue(loser)[approval]["action"] is None
    assign(loser, claimed, "release", 403)
    assign(loser, initial, "claim", 409)
    unowned = assign(winner, claimed, "release")
    assign(winner, initial, "claim", 409)
    claimed = assign(loser, unowned, "claim")
    rt.end()
    rt.start()
    admin = Member(rt, boot)
    winner = Member(rt, winner.login)
    loser = Member(rt, loser.login)
    restored = queue(loser)[approval]
    assert all(restored[k] == claimed[k] for k in ("owner","action","eventSeq","revision"))
    assert restored["waitingMs"] >= claimed["waitingMs"] and restored["overdue"]
    # 保留 Agent 的 view 和 debug，只撤回被引用 API 的读取范围，原归属即失效。
    admin.call("PUT", "/team/members/"+loser.principal["id"],
        dict(name=loser.principal["name"], revision=loser.principal["revision"], active=True,
             actions=["view","debug"], resources=dict(scope, apis=[])))
    loser.call("GET", "/overview?from=0&to=1", status=401)
    vacant = queue(winner)[approval]
    assert vacant["owner"] is None and vacant["action"] == "claim"
    assign(winner, assign(winner, vacant, "claim"), "release")
    assert events(rt) == before and not lab.model.writes and len(lab.model.posts) == count
    print("团队权限、同时争抢 200/409、过期修订、非本人退回、重启归属及撤权后重领通过。")
    if desktop:
        left, right = invite("值班甲"), invite("值班乙")
        browser(rt, "team", [left, right], **meta)
    assert events(rt) == before and not lab.model.writes and len(lab.model.posts) == count

    # 同一请求先停在连线再等待审批。上一步的跟进人及提交按钮不能作用于下一步。
    old = assign(winner, queue(winner)[pause], "claim")
    winner.call("POST", f"/runs/{pause}/breakpoints/{paused['edgeId']}/release", {}, 200)
    current = await_value(lambda: queue(winner).get(pause), lambda v: v and v["kind"] == "approval")
    assert current["eventSeq"] > old["eventSeq"] and current["owner"] is None and current["action"] == "claim"
    assign(winner, old, "release", 409)
    assign(winner, dict(current, eventSeq=old["eventSeq"]), "claim", 409)
    after = assign(winner, current, "claim")
    next_id = winner.call("GET", "/runs/"+pause)["pendingApproval"]["approvalId"]
    for rid, aid in ((approval, approval_id), (pause, next_id)):
        winner.call("POST", f"/runs/{rid}/approvals/{aid}/decision", dict(decision="reject"), 200)
    await_value(lambda: queue(winner), lambda r: not r)
    assign(winner, after, "release", 409)
    assert not lab.model.writes
    print("同一请求断点转审批，原跟进人和旧事件均不继承。拒绝后清单归零，业务写入 0 次。")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--mysql", action="store_true")
    cli.add_argument("--browser", action="store_true")
    args = cli.parse_args()
    service = Lab(seed=False)
    settings(service.rt, WAIT_TIMEOUT_MS=1000)
    with temporary_mysql() if args.mysql else nullcontext(), service:
        check(service, args.browser)

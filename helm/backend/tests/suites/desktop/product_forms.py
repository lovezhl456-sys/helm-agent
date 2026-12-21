"""资源表单。隔离的团队观察员和编辑人员，通过真实 Java 服务读写合成资源。"""
from tests.paths import BROWSER
import argparse
from contextlib import ExitStack, contextmanager, nullcontext
from http.server import ThreadingHTTPServer
from pathlib import Path
import subprocess
from threading import Thread

from tests.support.agent_workspace import graph
from tests.support.mysql_support import temporary_mysql
from tests.support.desktop.quality_browser_fixture import Hub
from tests.support.quality.knowledge import asset
from tests.support.identity import uid
from tests.support.catalog.workbooks import formula_sample
from tests.support.quality.quality_support import Lab
from tests.support.team import Member, enable


def seed(lab):
    schema = dict(type="object", properties={}, required=[])
    fn = asset(lab, "POST", "/functions", dict(id=uid(), draft=dict(
        name="核验金额", code="def main(inputs):\n    return {}", inputSchema=schema, outputSchema=schema)))
    kb = asset(lab, "POST", "/knowledge-bases", dict(name="售后库"))
    asset(lab, "POST", "/knowledge-bases/"+kb["id"]+"/faqs",
          dict(revision=kb["revision"], question="退款进度", answer="先查单"))
    srv = asset(lab, "POST", "/mcp/servers", dict(name="测试工具", endpoint=lab.model.url+"/mcp",
                tools=[dict(name="lookup", description="查询", inputSchema=schema)]))
    definition = dict(name="查询退款", method="GET", url=lab.model.url+"/refund", timeoutMs=3000,
                      auth=dict(mode="none"), inputs=[],
                      outputs=[dict(name="state", type="string", path="/status", required=True)])
    api = asset(lab, "POST", "/http-apis", dict(id=uid(), definition=definition))
    workflow = asset(lab, "POST", "/workflows", dict(graph=graph("试验流程", "已受理")))
    agent = lab.new_agent(dict(name="观察员测试", libraries=[kb["id"]]))
    empty = lab.new_agent(dict(name="没有历史的助手"))
    asset(lab, "POST", "/agents/"+agent+"/sessions", dict(id=uid()))
    return dict(fn=fn["id"], kb=kb["id"], mcp=srv["id"], api=api["id"],
                workflow=workflow["id"], agent=agent, empty=empty, endpoint=lab.model.url+"/refund")


@contextmanager
def website(member, role, meta):
    with ThreadingHTTPServer(("127.0.0.1", 0), Hub) as server:
        origin = "http://127.0.0.1:"+str(server.server_port)
        server.meta = dict(meta, origin=origin, fixture="product-forms-"+role)
        server.rt = member.rt
        server.fixture_member = member
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield origin
        finally:
            server.shutdown()
            thread.join(5)


def run(lab):
    meta = seed(lab)
    meta["formulaWorkbook"] = formula_sample()
    owner = Member(lab.rt, enable(lab.rt))
    resources = {k: ["*"] for k in ("knowledge", "functions", "apis", "mcp", "models", "agents", "workflows")}

    def grant(name, actions, scope):
        invite = owner.call("POST", "/team/members",
                            dict(name=name, active=True, actions=actions, resources=scope), 201)
        return Member(lab.rt, invite["accessKey"])

    viewer = grant("资源观察员", ["view"], resources)
    writer = grant("资源编辑", ["view", "edit", "debug"], resources)
    limited = grant("指定资源调试员", ["view", "debug"], {
        "apis": [meta["api"]], "agents": [meta["agent"]], "knowledge": [meta["kb"]], "models": ["*"]})
    editor = grant("指定资源编排员", ["view", "edit"], {
        "workflows": [meta["workflow"]], "agents": [meta["agent"]], "knowledge": [meta["kb"]], "models": ["*"]})
    roles = [(viewer, "reader"), (writer, "writer"), (limited, "limited"), (editor, "editor")]
    with ExitStack() as stack:
        urls = [stack.enter_context(website(person, kind, meta)) for person, kind in roles]
        subprocess.run(["node", "desktop/browser_product_forms.cjs", *urls],
                       cwd=BROWSER, timeout=180, check=True)
    assert not lab.model.writes
    assert not viewer.call("GET", "/agents/"+meta["empty"]+"/sessions")["items"]
    assert len(viewer.call("GET", "/agents/"+meta["agent"]+"/sessions")["items"]) == 5
    assert viewer.call("GET", "/agents/"+meta["agent"])["revision"] == 5
    assert len(lab.model.reads) == 8, lab.model.reads
    assert len(viewer.call("GET", "/http-apis")["items"]) == 5
    assert len(viewer.call("GET", "/mcp/servers")["items"]) == 5
    print("资源读回、分权、8 次回环查单、4 次受限会话创建与 0 次外部模型调用通过")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--mysql", action="store_true")
    args = cli.parse_args()
    with temporary_mysql() if args.mysql else nullcontext(), Lab(seed=False) as service:
        run(service)

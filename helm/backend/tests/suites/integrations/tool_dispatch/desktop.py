"""隔离浏览器提交真实画布，工具替身独立核对写入和查证次数。"""
import subprocess
from http.server import ThreadingHTTPServer
from threading import Thread
from uuid import uuid4

from tests.paths import BROWSER
from tests.support.desktop.quality_browser_fixture import Hub, browser_env
from tests.support.runtime_support import ROOT, Runtime, model_graph
from tests.support.models.operation import SECRET, encode, ticket_server


def workflow(rt):
    graph = model_graph("deepseek", "deepseek-flash")["graph"]
    graph["nodes"][2]["config"]["template"] = "不能改写已核验的结果"
    graph["nodes"][2]["x"] = 650
    graph["nodes"][1]["x"] = 440
    graph["nodes"].append(dict(id="scope", name="授权操作", type="variable", x=220, y=10,
                               config=dict(key="action", value="issue")))
    graph["edges"][0]["to"] = "scope"
    graph["edges"].append({"id": "allow", "from": "scope", "port": "next", "to": "p"})
    code, data = rt.api("POST", "/workflows", {"graph": graph}, str(uuid4()))
    assert code == 201, (code, data.get("error", {}).get("code"))
    return data["id"]


def run():
    for theme, fault in (("light", False), ("dark", True)):
        with ticket_server() as fixture, ThreadingHTTPServer(("127.0.0.1", 0), Hub) as web:
            fixture.arguments = [dict(requestId="request-07", quantity=1)]
            fixture.behavior = "after-write" if fault else "ok"
            fixture.skip_primary = not fault
            rt = Runtime(ROOT / "deploy/java-test-service.sh", fixture)
            rt.startup_timeout = 30
            rt.extra_env.update(HELM_FIXTURES_ONLY="1", MODEL_UI_TEST_LOCAL_MODELS_ONLY="1")
            try:
                rt.start()
                origin = f"http://127.0.0.1:{web.server_port}"
                web.rt = rt
                web.meta = dict(origin=origin, fixture="tool-dispatch", mcp=fixture.url, colorScheme=theme,
                                fault=fault, workflows=[workflow(rt), workflow(rt)])
                thread = Thread(target=web.serve_forever, daemon=True)
                thread.start()
                try:
                    subprocess.run(["node", "integrations/tool_dispatch/dispatch.cjs", origin], cwd=BROWSER,
                                   env=browser_env(), check=True, timeout=120)
                finally:
                    web.shutdown()
                    thread.join(5)
                # 每个画布在不同的工具服务上依次模拟来源不符、首次写入、同键重提。
                assert fixture.writes == [("issue", fixture.arguments[0])] * 2
                assert fixture.queries == ([dict(key="request-07")] * 2 if fault else [])
                primary, backup = "deepseek-flash", "deepseek-v4-pro"
                sequence = [primary] * 3 if fault else [primary, backup, primary, backup, backup, primary, backup]
                assert [req["model"] for req in fixture.requests] == sequence * 2
                assert all(len(req["tools"]) == 1 and req["tools"][0]["function"]["name"].endswith("_issue")
                           for req in fixture.requests)
                assert SECRET not in encode(fixture.requests) and "跳过工具的直接答复" not in encode(fixture.requests)
                print(theme, "模型请求", len(fixture.requests), "次，2 个服务各一次业务写入，只读查证", len(fixture.queries), "次")
            finally:
                rt.close()

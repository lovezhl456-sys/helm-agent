"""产品验收。隔离验证版本筛选、MCP 重试、函数差异应用和弹窗键盘操作。"""
from tests.paths import BROWSER
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from http.server import ThreadingHTTPServer
from pathlib import Path
import subprocess
import threading

from tests.support.mysql_support import temporary_mysql
from tests.support.release.history import seed
from tests.support.desktop.quality_browser_fixture import Hub
from tests.support.quality.knowledge import asset
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab


def receipt(lab):
    route = "/mcp/servers"
    body = dict(submissionId=uid(), name="隔离重试", endpoint=lab.model.url+"/mcp", tools=[],
                token="fixture-only")
    with ThreadPoolExecutor(2) as pool:
        first, second = pool.map(lambda _: asset(lab, "POST", route, body), range(2))
    assert first == second and first["revision"] == 1 and "token" not in first
    assert asset(lab, "GET", route)["items"] == [first]
    lab.rt.end()
    lab.rt.start()
    assert asset(lab, "POST", route, body) == first
    for changed in [dict(name="新名字"), dict(token="changed")]:
        asset(lab, "POST", route, dict(body, **changed), (409,))
    other = asset(lab, "POST", route, dict(body, submissionId=uid()))
    assert other["id"] != first["id"]
    target = route+"/"+first["id"]
    updated = asset(lab, "PUT", target, dict(body, revision=1, name="更新"))
    assert updated["revision"] == 2
    asset(lab, "POST", route, body, (409,))
    asset(lab, "DELETE", target, dict(revision=2))
    asset(lab, "POST", route, body, (409,))
    assert asset(lab, "GET", route)["items"] == [other]
    print("MCP 并发重试、重启、改动冲突、独立新建和删除后迟到请求通过")


def browser(lab):
    meta = seed(lab)
    with ThreadingHTTPServer(("127.0.0.1", 0), Hub) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        server.meta = dict(meta, origin=origin, fixture="product-actions")
        server.rt = lab.rt
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            subprocess.run(["node", "desktop/browser_product_actions.cjs", origin],
                           cwd=BROWSER, timeout=180, check=True)
        finally:
            server.shutdown()
            thread.join(5)
    lab.rt.end()
    lab.rt.start()
    assert len(asset(lab, "GET", "/mcp/servers")["items"]) == 5 and not lab.model.writes


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--mysql", action="store_true")
    args = cli.parse_args()
    with temporary_mysql() if args.mysql else nullcontext(), Lab(seed=False) as service:
        receipt(service)
        browser(service)

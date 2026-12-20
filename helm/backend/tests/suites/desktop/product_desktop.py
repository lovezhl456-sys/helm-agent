"""管理台桌面交互。仅在合成目录和临时成员的回环服务上运行。"""
from tests.paths import BACKEND, BROWSER, FIXTURES
import argparse
import hashlib
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread

from tests.support.catalog.catalog_fixture import populate
from tests.support.desktop.canvas_workflows import workflow
from tests.support.desktop.canvas_session import CanvasHub
from tests.support.desktop.quality_browser_fixture import browser_env
from tests.support.quality.quality_support import Lab
from tests.support.team import Member, enable





class DesktopHub(CanvasHub):
    def do_GET(self):
        if self.path.split("?")[0] == "/fixture/refund" and self.server.meta["fixture"] == "catalog-measure":
            return self.send_bytes(200, (FIXTURES / "wire-lab-refund.json").read_bytes())
        super().do_GET()


def measure_catalog(lab, server):
    """从同一份本地样本核验 ID 清单、交互结果与每组原始耗时。"""
    from tests.support.catalog.catalog_picker_fixture import populate as populate_pickers
    from tests.support.catalog.audit import scan
    from tests.support.catalog.catalog_scale_snapshot import snapshot
    from tests.support.deploy.catalog_metrics import check, LIMITS, PLAN, SOURCES, source
    from tests.support.mysql_support import enable as enable_mysql

    def get(path):
        status, body = lab.rt.api("GET", path)
        assert status == 200, (path.split("?")[0], status)
        return body

    populate_pickers(lab.rt)
    seed = lab.rt.dir / "catalog-scale.sqlite"
    snapshot(lab.rt, seed)
    enable_mysql(lab.rt, seed)
    lab.rt.start()
    pages = scan(get)
    origin = f"http://127.0.0.1:{server.server_port}"
    server.rt = lab.rt
    server.meta = dict(origin=origin, fixture="catalog-measure")
    results = BACKEND / "target/desktop-metrics"
    results.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="catalog-", dir=results) as run:
        completed = subprocess.run(["node", "catalog/browser_product_catalog_measure.cjs", origin, run, json.dumps(PLAN)],
                                   env=browser_env(), cwd=BROWSER, timeout=3600)
        batches = [json.loads((Path(run)/f"{i}.json").read_text()) for i in range(len(PLAN))]
    assert not lab.model.posts and not lab.model.writes
    result = dict(unit="ms", database="MySQL 8.4", concurrency=5, iterations=20,
                  scriptsSha256={k: hashlib.sha256(source(k).encode()).hexdigest() for k in SOURCES},
                  limits=LIMITS, pages=pages, **check(batches, pages))
    report = results/"mysql-catalog.json"
    report.write_text(json.dumps(result, ensure_ascii=False) + "\n", encoding="utf-8")
    print("原始耗时与逐页核对", report, result["groups"], flush=True)
    completed.check_returncode()
    assert not result["exceptions"], result["exceptions"]


def verify(lab, server, profiles, measure, check_pages=False):
    populate(lab.rt)
    # 单独放在工作流名称筛选范围外，重复测试不改变 12,037 项的基准值。
    origin = f"http://127.0.0.1:{server.server_port}"
    server.meta = dict(origin=origin, fixture="product-desktop",
                       agentId="20000000-0000-4000-8000-000000000001",
                       diagrams=[workflow(lab, n) for n in range(4, 8)])
    server.rt = lab.rt
    if measure or check_pages:
        script = "desktop/browser_product_metrics.cjs" if measure else "desktop/browser_product_pages.cjs"
        subprocess.run(["node", script, origin], env=browser_env(),
                       cwd=BROWSER, check=True, timeout=600)
        assert not lab.model.posts and not lab.model.writes
        return

    def check(mode):
        subprocess.run(["node", "desktop/browser_product_desktop.cjs", origin, mode, profiles],
                       cwd=BROWSER, env=browser_env(), check=True, timeout=300)

    check("personal")
    subprocess.run(["node", "desktop/browser_product_readability.cjs", origin],
                   cwd=BROWSER, env=browser_env(), check=True, timeout=180)
    owner = Member(lab.rt, enable(lab.rt))
    server.keys = {}
    for role in ("a", "b"):
        access = owner.call("POST", "/team/members", dict(
            name="桌面验收"+role, active=True, actions=["view", "edit", "debug"],
            resources={"agents": ["*"], "workflows": ["*"]}), 201)
        server.keys[role] = access["accessKey"]
    server.fixture_member = Member(lab.rt,server.keys["a"])
    check("team")
    saved = server.fixture_member.call("GET", "/agents/"+server.meta["agentId"])
    assert saved["config"]["name"] == "助手00001"
    assert not lab.model.posts and not lab.model.writes


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--measure", action="store_true", help="只测 011 工作流目录时延和 Agent 卡片滚动")
    modes.add_argument("--check-pages", action="store_true", help="逐页检查桌面布局、基础文字对比度、资源请求和控制台")
    modes.add_argument("--measure-catalog", action="store_true", help="在临时 MySQL 中核对 5 份清单与 60 组目录和选择器性能")
    args = parser.parse_args()
    if not __debug__:
        parser.error("验收须启用断言")
    with Lab(seed=False) as lab, ThreadingHTTPServer(("127.0.0.1", 0), DesktopHub) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            if args.measure_catalog:
                measure_catalog(lab, server)
            else:
                with TemporaryDirectory(prefix="helm-desktop-test-") as profiles:
                    verify(lab, server, profiles, args.measure, args.check_pages)
        finally:
            server.shutdown()
            thread.join(5)

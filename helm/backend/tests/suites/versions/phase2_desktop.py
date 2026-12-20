"""Q46–48。临时 Java、合成模型及隔离数据库，实测版本中心桌面操作。"""
from tests.paths import BROWSER
import argparse
from contextlib import nullcontext
from http.server import ThreadingHTTPServer
import subprocess
import threading
from tests.support.mysql_support import temporary_mysql
from tests.support.release.versions import ap, draft, versions
from tests.support.desktop.quality_browser_fixture import Hub
from tests.support.quality.knowledge import asset
from tests.support.quality.quality_support import Lab
from tests.support.release.history import seed


def browser(lab):
    meta = seed(lab)
    saved = draft(lab)
    with ThreadingHTTPServer(("127.0.0.1", 0), Hub) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        server.meta = dict(meta, origin=origin, fixture="phase2-versions")
        server.rt = lab.rt
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            subprocess.run(["node", "operations/browser_phase2_versions.cjs", origin],
                           cwd=BROWSER, timeout=180, check=True)
        finally:
            server.shutdown()
            thread.join(5)
    # 页面在四个视口和主题组合中重复提交相同配置，只应各生成一份新候选。
    lab.rt.end()
    lab.rt.start()
    listing = versions(lab, limit=50)
    assert len(listing["items"]) == 15 and listing["stableReleaseId"] == meta["stable"]
    live = listing["occupying"]
    assert live["experimentId"] == meta["second"] and live["activeBps"] == 100
    assert live["pendingApproval"]["approvalId"] == meta["approval"]
    assert live["pendingApproval"]["status"] == "approved" and live["pendingApproval"]["targetBps"] == 10000
    assert draft(lab) == saved and asset(lab, "GET", ap(lab))["config"]["opening"] == "请提供退款申请时间。"
    restored = versions(lab, sourceKind="restore")["items"]
    assert len(restored) == 1 and restored[0]["restoreFromReleaseId"] == meta["previous"]
    assert restored[0]["baseReleaseId"] == meta["stable"] and not lab.model.writes
    print("重启读回通过。草稿、两类候选、当前稳定版、实验 1% 及待生效审批记录互不覆盖。")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--mysql", action="store_true")
    args = cli.parse_args()
    with temporary_mysql() if args.mysql else nullcontext(), Lab(seed=False) as service:
        browser(service)

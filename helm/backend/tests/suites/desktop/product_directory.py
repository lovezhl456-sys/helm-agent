"""桌面目录长列表回归，全部读写使用一次性 SQLite 与回环 Java 服务。"""
from tests.paths import BROWSER
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
import subprocess

from tests.support.catalog.catalog_fixture import populate
from tests.support.desktop.quality_browser_fixture import Hub
from tests.support.quality.quality_support import Lab


def verify():
    with Lab(seed=False) as lab, ThreadingHTTPServer(("127.0.0.1", 0), Hub) as server:
        server.rt = lab.rt
        populate(lab.rt)

        def category(name, parent=""):
            status, body = lab.rt.api("POST", "/catalog/workflows/categories", {"name": name, "parentId": parent})
            assert status == 201, status
            return body["id"]

        parent = category("售后")
        child = category("退款", parent)
        origin = f"http://127.0.0.1:{server.server_port}"
        server.meta = dict(fixture="product-directory", origin=origin, parent=parent, child=child)
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            subprocess.run(["node", "desktop/browser_product_directory.cjs", origin],
                           cwd=BROWSER, check=True, timeout=240)
            assert not lab.model.posts and not lab.model.writes
        finally:
            server.shutdown()
            worker.join(5)


if __name__ == "__main__":
    verify()

"""R17 的真实前端，完整请求响应由浏览器内固定的 78 节点样本提供。"""
from tests.paths import BROWSER
from http.server import ThreadingHTTPServer
from pathlib import Path
import subprocess
import threading
from tests.support.desktop.quality_browser_fixture import Hub


class Static(Hub):
    def proxy(self):
        self.send_bytes(404, b"{}")


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", 0), Static) as server:
        server.meta = dict(origin=f"http://127.0.0.1:{server.server_port}", fixture="phase1-trace")
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            subprocess.run(["node", "operations/browser_phase1_trace.cjs", str(server.server_port)],
                           cwd=BROWSER, timeout=100, check=True)
        finally:
            server.shutdown()
            worker.join(5)

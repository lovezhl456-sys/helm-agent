"""画布产品验收。仅访问独立 Java 进程与临时 SQLite，联网失败由浏览器的本机路由模拟。"""
from tests.paths import BROWSER
import subprocess
from http.server import ThreadingHTTPServer
from threading import Thread
from tests.support.desktop.quality_browser_fixture import Hub
from tests.support.quality.quality_support import Lab
from tests.support.desktop.canvas_workflows import workflow


if __name__ == "__main__":
    with Lab(seed=False) as lab, ThreadingHTTPServer(("127.0.0.1", 0), Hub) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        server.rt = lab.rt
        server.meta = dict(origin=origin, fixture="canvas-product", large=workflow(lab, 24),
                           examples=[workflow(lab, 4) for i in range(4)],
                           timing=[workflow(lab, 4) for i in range(4)])
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            # 原有画布操作之外，四种桌面组合各增加四段软线采样和保存回执延迟。
            subprocess.run(["node", "canvas/browser_product_canvas.cjs", origin],
                           cwd=BROWSER, check=True, timeout=170+4*30)
            assert not lab.model.posts and not lab.model.writes
        finally:
            server.shutdown()
            thread.join(5)

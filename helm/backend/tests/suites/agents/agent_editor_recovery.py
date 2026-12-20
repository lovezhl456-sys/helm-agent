"""Agent 新建、调试会话及资源读取异常。使用临时数据库、真实 HTTP 入口和本地模型替身。"""
from tests.paths import BROWSER
import argparse
from contextlib import nullcontext
from http.server import ThreadingHTTPServer
from pathlib import Path
import subprocess
import threading

from tests.support.mysql_support import temporary_mysql
from tests.support.desktop.quality_browser_fixture import Hub
from tests.support.quality.quality_support import Lab


def run(lab):
    with ThreadingHTTPServer(("127.0.0.1", 0), Hub) as server:
        server.rt = lab.rt
        origin = f"http://127.0.0.1:{server.server_port}"
        server.meta = dict(origin=origin, fixture="agent-editor-recovery")
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            subprocess.run(["node", "agents/browser_agent_editor_recovery.cjs", origin],
                           cwd=BROWSER, check=True, timeout=180)
        finally:
            server.shutdown()
            worker.join(5)
    assert not lab.model.writes


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mysql", action="store_true")
    with temporary_mysql() if parser.parse_args().mysql else nullcontext(), Lab(seed=False) as service:
        run(service)

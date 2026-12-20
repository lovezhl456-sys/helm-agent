"""R01/R02 桌面验收。使用隔离的同源页面、Java 应用与本机 HTTP 接收器。"""
from tests.paths import BROWSER
import argparse
import contextlib
import json
import subprocess
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

from tests.support.workflow import node, edge
from tests.support.mysql_support import temporary_mysql
from tests.support.execution.approvals import SCOPES, api_body, branch_graph, legacy_alias, save, workflow
from tests.support.desktop.quality_browser_fixture import Hub
from tests.support.quality.quality_support import Lab


def seed(lab, scope):
    ref = save(lab, "/http-apis", api_body(lab))["id"]
    nodes, edges = branch_graph(ref, scope, approve=scope=="workflow")
    next(n for n in nodes if n["id"] == "send")["config"]["bindings"]["order"]["path"] = "question"
    for n, (x, y) in zip(nodes, [(20,200), (240,200), (480,100), (480,300), (710,200), (950,200), (1190,200)]):
        n.update(x=x, y=y)
    if scope == "workflow":
        nodes[-1].update(x=710,y=50)
    if scope != "workflow":
        lookup = node("lookup", "api", dict(apiId=legacy_alias(lab, scope), bindings={}))
        lookup.update(x=825, y=400)
        nodes.append(lookup)
        edges = [e for e in edges if e["from"] != "join"] + [edge("join", "lookup"), edge("lookup", "send")]
    return workflow(lab, nodes, edges)


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysql", action="store_true")
    args = parser.parse_args()
    with temporary_mysql() if args.mysql else contextlib.nullcontext(), Lab(seed=False) as lab, \
            ThreadingHTTPServer(("127.0.0.1",0), Hub) as server:
        server.rt = lab.rt
        server.meta = dict(origin="http://127.0.0.1:" + str(server.server_port),
                           fixture="phase1-conversation", model=lab.model.url)
        assert server.server_port not in (8080, 18080)
        params = dict(port=server.server_port, model=lab.model.url,
                      runs=[{k:seed(lab,k) for k in SCOPES} for _ in range(2)])
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            subprocess.run(["node","operations/browser_phase1_conversation.cjs",json.dumps(params)],
                           cwd=BROWSER, timeout=160, check=True)
            assert lab.model.writes == [{"order":"B2048"}] * 6, lab.model.writes
            print("桌面重开和真实试运行通过，回环业务 API 收到 6 次 B2048。")
        finally:
            server.shutdown()
            worker.join(5)


if __name__ == "__main__":
    run()

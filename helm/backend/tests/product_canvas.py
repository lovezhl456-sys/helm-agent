"""画布产品验收。仅访问独立 Java 进程与临时 SQLite，联网失败由浏览器的本机路由模拟。"""
import subprocess
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from agent_preprocessors import check_api, edge, node
from quality_browser_fixture import Hub
from quality_support import Lab, uid


def workflow(lab, count):
    nodes = [node("start", "start", dict(sample="测试"))]
    nodes.extend(node("step"+str(n), "prompt", dict(template="处理{{question}}")) for n in range(1, count-1))
    nodes.append(node("end", "end", dict(template="结束")))
    for n, item in enumerate(nodes):
        item.update(x=240*n, y=150)
    graph = dict(version=1, name="键盘验收 "+str(count), nodes=nodes,
                 edges=[edge(a["id"], b["id"]) for a, b in zip(nodes, nodes[1:])])
    return check_api(lab, "POST", "/workflows", dict(graph=graph), 201, uid())["id"]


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
            subprocess.run(["node", "browser_product_canvas.cjs", origin],
                           cwd=Path(__file__).parent, check=True, timeout=170+4*30)
            assert not lab.model.posts and not lab.model.writes
        finally:
            server.shutdown()
            thread.join(5)

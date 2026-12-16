"""画布连续性。隔离服务、临时浏览器资料与测试成员，不连接正式服务。"""
from http.server import ThreadingHTTPServer
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread

from product_canvas import workflow
from quality_browser_fixture import Hub
from quality_support import Lab
from team_acceptance import Member, enable


class CanvasHub(Hub):
    def do_POST(self):
        # 只在本次临时回环服务中选择已由测试成员登录的会话，不向浏览器暴露会话本身。
        if self.path in ("/fixture/member/a", "/fixture/member/b"):
            assert self.headers.get("Origin") == self.server.meta["origin"]
            self.server.fixture_member = Member(self.server.rt, self.server.keys[self.path[-1]])
            return self.send_bytes(200, b"{}")
        self.proxy()


def verify_members(lab, server, target):
    owner = Member(lab.rt, enable(lab.rt))
    server.keys = {}
    for role in ("a", "b"):
        grant = owner.call("POST", "/team/members", dict(name="隔离编排员"+role,
            active=True, actions=["view", "edit", "debug"], resources={"workflows":["*"]}), 201)
        server.keys[role] = grant["accessKey"]
    a, b = (Member(lab.rt, key) for key in server.keys.values())
    path = "/workflows/"+target
    first = a.call("GET", path)
    second = b.call("GET", path)
    assert first["editorScope"] != second["editorScope"]
    stale = dict(editorScope=first["editorScope"], graph=dict(first["graph"], name="旧页"))
    for method, url, body in [("PUT", path, dict(stale, revision=1)), ("POST", "/workflows", stale)]:
        reply = b.call(method, url, body, 403)
        assert reply["error"]["code"] == "WORKFLOW_EDITOR_CHANGED"
    assert b.call("GET", path) == second
    server.fixture_member = a


if __name__ == "__main__":
    with Lab(seed=False) as lab, ThreadingHTTPServer(("127.0.0.1", 0), CanvasHub) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        server.rt = lab.rt
        cases = [{name: workflow(lab, 4) for name in ("drag","offline","other","conflict","team")} for _ in range(4)]
        server.meta = dict(origin=origin, fixture="canvas-continuity", cases=cases)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with TemporaryDirectory(prefix="helm-canvas-profile-") as temp:
                for mode in ("personal", "team"):
                    if mode == "team":
                        verify_members(lab, server, cases[0]["team"])
                    subprocess.run(["node", "browser_canvas_continuity.cjs", origin, mode, temp],
                                   cwd=Path(__file__).parent, check=True, timeout=240)
            assert not lab.model.posts and not lab.model.writes
        finally:
            server.shutdown()
            thread.join(5)

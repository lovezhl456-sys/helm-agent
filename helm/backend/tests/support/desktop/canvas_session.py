"""隔离浏览器内切换已授权测试成员。"""
from tests.support.desktop.quality_browser_fixture import Hub
from tests.support.team import Member


class CanvasHub(Hub):
    def do_POST(self):
        # 只在本次临时回环服务中选择已由测试成员登录的会话，不向浏览器暴露会话本身。
        if self.path in ("/fixture/member/a", "/fixture/member/b"):
            assert self.headers.get("Origin") == self.server.meta["origin"]
            self.server.fixture_member = Member(self.server.rt, self.server.keys[self.path[-1]])
            return self.send_bytes(200, b"{}")
        self.proxy()

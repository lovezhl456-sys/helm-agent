"""售后链路验证使用的同源 HTTP 服务和计数入口。"""
import json
from urllib.parse import urlsplit
from tests.support.desktop.quality_browser_fixture import Hub


class JourneyHub(Hub):
    def do_GET(self):
        if urlsplit(self.path).path=="/fixture/count":
            lab=self.server.lab
            payments=self.server.payments
            return self.send_bytes(200,json.dumps(dict(
                model=len(lab.model.posts),read=len(payments.reads),write=len(payments.writes)+len(lab.model.writes))).encode())
        return super().do_GET()

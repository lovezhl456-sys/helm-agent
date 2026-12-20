"""受保护表格桌面验收。只在独立临时数据库登记两个引用方，测试完成后退出并回收。"""
import json
import signal
import sys
from http.server import ThreadingHTTPServer
from tests.support.catalog.sheets import sheet
from tests.support.desktop.quality_browser_fixture import Hub, PREFIX
from tests.support.quality.knowledge import asset, prepare
from tests.support.quality.quality_support import Lab


def prepare_fixture(lab):
    lib=asset(lab,"POST","/knowledge-bases",dict(name="门店售后 · 审核演练"))["id"]
    kb="/knowledge-bases/"+lib
    asset(lab,"POST",kb+"/import",sheet(1,[("A","尺码问题","第一次答复"),("B","联系商家","商家入口")],tags=["换货"]))
    a,b=asset(lab,"GET",kb+"/chunks?sort=source")["chunks"]
    asset(lab,"PUT",kb+"/chunks/"+a["id"],dict(asset(lab,"GET",kb+"/chunks/"+a["id"]),active=False))
    asset(lab,"POST",kb+"/faqs",dict(revision=3,question="门店怎样换货",answer="联系门店",tags=["换货"]))
    for name in ("售后助手","门店助手"):
        prepare(lab,dict(name=name,libraries=[lib],contentTags=["换货"]))
    return dict(libraryId=lib,chunkId=a["id"],removed=b["id"])


if __name__=="__main__":
    signal.signal(signal.SIGTERM,lambda *_:sys.exit(0))
    signal.signal(signal.SIGINT,lambda *_:sys.exit(0))
    with Lab(seed=False) as lab, ThreadingHTTPServer(("127.0.0.1",0),Hub) as server:
        server.rt=lab.rt
        origin=f"http://127.0.0.1:{server.server_port}"
        server.meta=dict(prepare_fixture(lab),origin=origin,fixture="knowledge-protected-011")
        print(json.dumps(server.meta),flush=True)
        server.serve_forever()

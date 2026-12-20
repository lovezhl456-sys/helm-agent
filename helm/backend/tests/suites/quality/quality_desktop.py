"""启动同源隔离站并运行四组桌面验收。浏览器测试失败时也关闭临时 Java 与 HTTP 服务。"""
from tests.paths import BROWSER
from http.server import ThreadingHTTPServer
from pathlib import Path
import json, subprocess, threading
from tests.support.desktop.quality_browser_fixture import Hub, prepare
from tests.support.quality.quality_support import Lab

def run():
    with Lab() as lab, ThreadingHTTPServer(("127.0.0.1",0),Hub) as server:
        server.rt=lab.rt
        server.meta=prepare(lab,False)
        base=f"http://127.0.0.1:{server.server_port}"
        server.meta.update(fixture="model-ui-quality-009",origin=base,port=server.server_port,
                           url=base+"/practice/model-ui/agents.html",
                           workbench=base+"/practice/model-ui/quality.html?agent="+lab.agent+"&view=inspection")
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            proc=subprocess.run(["node","quality/browser_quality_chain.cjs",base],cwd=BROWSER,
                                stdout=subprocess.PIPE,text=True,check=True,timeout=300)
            runs=json.loads(proc.stdout)
            assert len(runs)==4 and all(len(r["stories"])==8 and not r["errors"] for r in runs)
            return runs
        finally:
            server.shutdown()
            worker.join(5)

if __name__=="__main__":print(json.dumps(run(),ensure_ascii=False))

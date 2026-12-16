"""013 AC-021 与 010 AC-051 的桌面夹具。入口在动态回环端口，不加载用户数据。"""
import argparse
import contextlib
import json
import signal
import subprocess
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

from execution_journeys import journey, degraded, Payments
from quality_browser_fixture import Hub, PREFIX, browser_env
from desktop_canvas import prepare as same_source
from quality_support import Lab, uid
from workflow_revision_status import version_fixture


class JourneyHub(Hub):
    def do_GET(self):
        if urlsplit(self.path).path=="/fixture/count":
            lab=self.server.lab
            payments=self.server.payments
            return self.send_bytes(200,json.dumps(dict(
                model=len(lab.model.posts),read=len(payments.reads),write=len(payments.writes)+len(lab.model.writes))).encode())
        return super().do_GET()


def seed_quality_directory(db,source):
    """仅给本次临时库填充目录，目标 Agent 必须排在新增的 10001 项之后。"""
    import time
    def key(group,i):
        return f"{group}0000000-0000-4000-8000-{i:012d}"
    def name(i):
        return "同名客服" if i<3 else f"巡检客服{i:05d}"
    ids=range(1,10002)
    now=int(time.time()*1000)
    db.executemany("""INSERT INTO workflows(id,name,revision,graph_json,graph_hash,create_hash,created_ms,updated_ms)
        SELECT ?,?,revision,graph_json,graph_hash,create_hash,0,? FROM workflows WHERE id=(SELECT workflow_id FROM agents WHERE id=?)""",
        ((key(5,i),name(i),now+i,source) for i in ids))
    db.executemany("""INSERT INTO agents SELECT ?,?,json_set(config,'$.name',?),revision,template_revision,
        template_graph,applied_revision,create_hash,? FROM agents WHERE id=?""",
        ((key(2,i),key(5,i),name(i),now+i,source) for i in ids))
    assert db.execute("SELECT count(*) FROM agents").fetchone()[0]>10001
    return key(2,4836)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--jar")
    parser.add_argument("--check",action="store_true",help="用无头浏览器跑完四组售后回放、审批与版本采用，再退出")
    parser.add_argument("--approval-copy",action="store_true",help="仅在这份临时副本中验证撤销、重建和回执中断")
    parser.add_argument("--navigation",action="store_true",help="在审批副本额外准备万条 Agent 目录")
    parser.add_argument("--port",type=int,default=0)
    args=parser.parse_args()
    if not __debug__:
        parser.error("桌面验收必须启用断言")
    if args.check and (args.port or args.approval_copy or args.navigation):
        parser.error("--check 使用独立售后样本和动态回环端口")
    if args.navigation and not args.approval_copy:
        parser.error("--navigation 必须与 --approval-copy 同用")
    assert args.port==0 or args.port>10000
    signal.signal(signal.SIGTERM,lambda *_:sys.exit(0))
    signal.signal(signal.SIGINT,lambda *_:sys.exit(0))
    with Lab(seed=False,jar=args.jar) as lab, contextlib.closing(Payments()) as payments, \
            ThreadingHTTPServer(("127.0.0.1",args.port),JourneyHub) as server:
        server.rt=lab.rt
        server.lab=lab
        server.payments=payments
        first=journey(lab,payments)
        if args.approval_copy:
            import sqlite3,time
            # B 为第 101 份。加入 100 份已被阻断的报告，只在当前隔离副本设置历史行。
            with sqlite3.connect(lab.rt.dir/"workflows.sqlite3") as db:
                for number in range(100):
                    batch,gate=uid(),uid()
                    now=int(time.time()*1000)+number
                    for table,key,source in [("batches",batch,first["oldBatchId"]),("gates",gate,first["oldGateId"])]:
                        row=json.loads(db.execute("SELECT doc FROM quality_"+table+" WHERE id=?",(source,)).fetchone()[0])
                        row.update(id=key,batchId=batch,gateId=gate,automatic=False)
                        if table=="gates":row.update(decision="blocked",parentId=batch)
                        db.execute("INSERT INTO quality_"+table+" VALUES(?,?,?,'completed',1,?,?,?)",
                                   (key,lab.agent,row.get("parentId"),now,now,json.dumps(row)))
                if args.navigation:
                    alternate=seed_quality_directory(db,first["agentId"])
            origin=f"http://127.0.0.1:{server.server_port}"
            server.meta=dict(origin=origin,fixture="helm-010-approval-copy",journey=first)
            if args.navigation:
                server.meta.update(fixture="helm-010-navigation",alternate=alternate)
            print(origin+PREFIX+"logs.html",flush=True)
            server.serve_forever()
            return
        samples=[degraded(lab,payments,interrupt=False) for _ in range(4)]
        nested=same_source(lab)
        origin=f"http://127.0.0.1:{server.server_port}"
        server.meta=dict(origin=origin,fixture="helm-013-execution",journey=first,degraded=samples[0],samples=samples,nested=nested,versions=version_fixture(lab,False))
        if args.check:
            thread=Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                subprocess.run(["node","browser_execution_check.cjs",origin],
                               cwd=Path(__file__).parent,env=browser_env(),check=True,timeout=360)
                assert not payments.writes and not lab.model.writes
            finally:
                server.shutdown()
                thread.join(5)
            return
        print(origin+PREFIX+"logs.html",flush=True)
        server.serve_forever()


if __name__=="__main__":
    main()

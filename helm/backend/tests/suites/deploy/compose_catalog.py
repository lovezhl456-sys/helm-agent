"""012 AC-017，只在匿名新建的四服务 Compose 项目中导入及核对 011 标准样本。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request

from tests.support.catalog.audit import http
from tests.support.runtime_support import ROOT, free_port


HELM = ROOT.parent
FIXTURE = ROOT / "tests/fixtures/wire-lab-refund.json"


def run(snapshot, output):
    snapshot = snapshot.resolve(strict=True)
    source_hash = hashlib.sha256(snapshot.read_bytes()).hexdigest()
    with sqlite3.connect(snapshot.as_uri()+"?mode=ro&immutable=1", uri=True) as db:
        for table in ("agents", "functions", "kb_libraries", "kb_chunks"):
            if db.execute("SELECT COUNT(*) FROM "+table).fetchone() != (12037,):
                raise SystemExit("只接受 011 规模样例")
        if db.execute("SELECT COUNT(*) FROM workflows").fetchone() != (36113,):
            raise SystemExit("工作流样本数不一致")
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    project = "helm_catalog_"+secrets.token_hex(7)
    port = free_port()
    if port in (8080, 8794):
        raise SystemExit("临时端口无效")
    origin = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory(prefix="helm-catalog-") as tmp:
        root = Path(tmp)
        private = root/"private"
        env = {**os.environ,"COMPOSE_PROJECT_NAME":project,"HELM_PORT":str(port),
               "HELM_PRIVATE_DIR":str(private),"HELM_DB_ROLE":"serving","HELM_ALLOWED_ORIGINS":"",
               "HELM_TEAM_FILE":"","HELM_MCP_TRIALS":"","HELM_ENVIRONMENT":"docker"}
        gateway = root/"gateway.conf"
        marker = "    location / { return 404; }"
        raw = (HELM/"deploy/gateway.conf").read_text()
        assert raw.count(marker)==1
        gateway.write_text(raw.replace(marker,"    location = /fixture/refund { default_type application/json; alias /fixture/refund.json; }\n"+marker))
        override = root/"override.json"
        override.write_text(json.dumps({"services":{"nginx":{"volumes":[
            str(gateway)+":/etc/nginx/conf.d/default.conf:ro",str(FIXTURE)+":/fixture/refund.json:ro"]}}}))
        def cmd(*args):
            result = subprocess.run(args,cwd=HELM,env=env,text=True,capture_output=True,timeout=720)
            if result.returncode:
                raise RuntimeError((args[:3],result.stderr[-900:],result.stdout[-260:]))
            return result.stdout.strip()

        def compose(*args):
            return cmd("docker","compose","-p",project,"-f","compose.yaml","-f",str(override),*args)

        def fetch(path):
            with urllib.request.urlopen(origin+path,timeout=8) as r:
                assert r.status==200
                return r.read()

        def save(name, data):
            (output/name).write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n")

        print("独立目录验收",project,origin,source_hash,flush=True)
        cmd(sys.executable,"-B","deploy/prepare.py")
        cmd(sys.executable,"-B","deploy/prepare.py","--snapshot",str(snapshot))
        manifest={"sourceSha256":source_hash,"project":project,"origin":origin,"jobs":{},"images":{}}
        try:
            compose("up","-d","mysql")
            for mode in ("init","import","reconcile","activate"):
                print("执行迁移作业",mode,flush=True)
                result=compose("run","--rm","-e","MODEL_UI_DB_JOB="+mode,"migrate")
                rows=[json.loads(row) for row in result.splitlines() if row.startswith("{")]
                save(mode+".json",rows)
                manifest["jobs"][mode]=len(rows)
            compose("up","--no-build","-d")
            for _ in range(90):
                try:
                    health=json.loads(fetch("/api/model-ui/v1/health"))
                    if health.get("readReady") and health.get("writeReady") and health.get("database")=="mysql":
                        break
                except OSError:
                    pass
                time.sleep(1)
            else:
                raise AssertionError("隔离入口未就绪")
            assert not health["modelConfigured"] and health["capabilities"]["catalog"]
            required={"mysql","nginx","frontend","backend"}
            assert set(compose("ps","--services","--status","running").splitlines())==required
            assert compose("port","nginx","8080")==f"127.0.0.1:{port}"
            for svc in sorted(required):
                cid=compose("ps","-q",svc)
                digest=cmd("docker","inspect","--format","{{.Image}}",cid)
                tag=env["HELM_"+svc.upper()+"_IMAGE"]
                assert cmd("docker","image","inspect","--format","{{.Id}}",tag)==digest
                manifest["images"][svc]={"tag":tag,"imageId":digest}
            assert fetch("/fixture/refund")==FIXTURE.read_bytes()
            for page in ("overview.html","resources.html","knowledge.html","agents.html","workflows.html","functions.html"):
                assert fetch("/practice/model-ui/"+page)==(HELM/"frontend"/page).read_bytes(),page
            save("instance.json",manifest)
            print("四服务与六个静态入口就绪。输入 scan 核对分页，输入 stop 清理本项目。",flush=True)
            for line in sys.stdin:
                if line.strip()=="stop":
                    return
                if line.strip()=="scan":
                    metrics=http(origin)
                    save("pages.json",metrics)
                    print("逐页核对完成",flush=True)
        finally:
            compose("down","--volumes")
            print("已清理",project,flush=True)


if __name__=="__main__":
    signal.signal(signal.SIGTERM,lambda *_:sys.exit(0))
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot",type=Path)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    run(args.snapshot,args.output)

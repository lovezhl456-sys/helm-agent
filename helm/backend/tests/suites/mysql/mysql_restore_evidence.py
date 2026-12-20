"""在两个独立 MySQL 8.4 临时容器间还原测试业务库、加密凭据目录和配套密钥。

只使用本进程与新建子进程的 mysql_support 临时库。无外部 DSN、备份路径或真实服务参数。
"""
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing, contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import multiprocessing
from pathlib import Path
import re
import secrets
import shutil
import tempfile
import threading

from tests.support.authoring_fixture import AuthoringFixture
from tests.support.mysql.concurrency import isolated, scalar
from tests.support.mysql_support import attach, config, dbsql, docker, ensure_database_server, job
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.runtime_support import request_of


@contextmanager
def authenticated_api():
    """回环 HTTP 服务记录实际解密出的版本，不记录凭据原文。"""
    keys = [secrets.token_hex(24), secrets.token_hex(24)]
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            token = self.headers.get("Authorization")
            version = next((i for i, secret in enumerate(keys, 1) if token == "Bearer " + secret), None)
            calls.append(version)
            body = json.dumps({"status": f"v{version}"}).encode()
            self.send_response(200 if version else 401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/status", keys, calls
        finally:
            server.shutdown()
            worker.join(timeout=3)


def snapshot(db):
    cid, _, _ = ensure_database_server()
    assert re.fullmatch("qa_[a-f0-9]{16}", db)
    assert dbsql("SELECT DATABASE()", db).strip() == db
    # MySQL 输出的 SHOW CREATE 直接回灌会改变部分列的显式 CHARACTER SET，
    # 破坏版本校验。用原包创建结构，行转储只允许覆盖该空库的初始化记录。
    cmd = ('MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysqldump -uroot --single-transaction '
           '--no-create-info --replace --no-tablespaces --hex-blob --set-gtid-purged=OFF '
           '--order-by-primary --skip-comments --skip-dump-date --skip-add-drop-table '
           '--skip-add-locks --skip-extended-insert --default-character-set=utf8mb4 ')
    return docker("exec", cid, "sh", "-c", cmd + db).stdout


def watermarks(db):
    rows = dbsql("""SET SESSION information_schema_stats_expiry=0;
        SELECT table_name, AUTO_INCREMENT FROM information_schema.tables
        WHERE table_schema=DATABASE() AND AUTO_INCREMENT IS NOT NULL ORDER BY table_name;""", db)
    out = {}
    for item in rows.splitlines():
        table, value = item.split()
        assert re.fullmatch("[a-z0-9_]+", table) and int(value) > 0
        out[table] = int(value)
    assert "quality_commands" in out
    return out


def pending_api(rt, url, keys):
    asset = uid()
    desc = dict(name="恢复后查单", method="POST", auth={"mode": "bearer"}, url=url,
                inputs=[{"name":"order", "in":"body", "type":"string", "target":"order"}],
                outputs=[dict(name="state", type="string", path="status")])
    code, doc = rt.api("POST", "/http-apis", dict(id=asset, definition=desc, secret=keys[0]))
    assert code == 201 and doc["revision"] == 1
    graph = request_of()["graph"]
    graph["nodes"][1].update(type="api", name="冻结接口",
                             config=dict(apiId=asset, bindings={"order": {"source":"literal", "value":"A1024"}}))
    graph["nodes"][-1]["config"] = {"template":"{{apiResult.state}}"}
    graph["nodes"].append(dict(id="pause", type="human", name="待批准任务", x=0, y=0))
    for edge in graph["edges"]:
        if edge["to"] == "p":
            edge["to"] = "pause"
    graph["edges"].append(dict(id="go", port="next", to="p", **{"from":"pause"}))
    rid = rt.create(dict(graph=graph, input="恢复后验收"))
    approval = rt.wait(rid, {"waiting_approval"})["pendingApproval"]["approvalId"]
    code, doc = rt.api("PUT", "/http-apis/"+asset, dict(revision=1, definition=desc, secret=keys[1]))
    assert code == 200 and doc["revision"] == 2
    return dict(asset=asset, run=rid, approval=approval)


def invoke_pinned(lab, server):
    lab.model.tool = True
    evidence = ("SELECT COUNT(*) FROM resource_evidence WHERE kind='mcp' "
                f"AND resource_id='{server}/echo' AND revision='1' AND success=1")
    before = int(scalar(lab, evidence))
    rid = lab.turn("调用 echo")["runId"]
    doc = lab.wait(rid)
    assert doc["request"]["status"] == "succeeded", doc["request"].get("error", {}).get("code")
    assert doc["request"]["releaseId"] == lab.release
    calls = [c for c in doc["calls"] if c["type"] == "mcp"]
    assert len(calls) == 1 and calls[0]["targetId"] == server+"/echo" and calls[0]["selectedAttempt"]
    assert int(scalar(lab, evidence)) == before+1
    return rid, calls[0]["attemptId"]


def prepare(lab, tool, url, api_keys, new_token, bundle):
    rt = lab.rt
    cfg = rt.dir/"mysql.json"
    desc = dict(name="恢复验收 MCP", endpoint=tool.url+"/mcp", tools=[tool.echo])
    code, service = rt.api("POST", "/mcp/servers", dict(desc, token="test-mcp-credential"))
    assert code == 200 and service["revision"] == 1
    lab.agent = lab.new_agent({"tools":[service["id"]+"/echo"]})
    lab.release = lab.register(lab.agent)
    rid, attempt = invoke_pinned(lab, service["id"])
    # 新凭据不能通过回环工具校验，恢复后必须使用稳定版当时记录的旧凭据。
    code, current = rt.api("PUT", "/mcp/servers/"+service["id"], dict(desc, revision=1, token=new_token))
    assert code == 200 and current["revision"] == 2
    pending = pending_api(rt, url, api_keys)
    rt.end()
    frozen = job(cfg, "freeze")[-1]
    assert frozen["mode"] == "frozen" and frozen["businessWrite"]
    # 留出确定的空洞。只按 MAX(store_seq)+1 还原会复用现有业务水位之前的编号。
    scalar(lab, "ALTER TABLE quality_commands AUTO_INCREMENT=4096")
    assert job(cfg, "check")[-1]["mode"] == "frozen"
    refs = scalar(lab, """SELECT secret_ref FROM http_asset_credentials UNION
        SELECT bearer_ref FROM mcp_servers UNION
        SELECT bearer_ref FROM mcp_server_versions""").splitlines()
    historical = scalar(lab, "SELECT bearer_ref FROM mcp_server_versions WHERE revision=1")
    assert historical in refs and len(refs) >= 4
    # 备份使用冻结后的同一代次，回环模型配置、密钥独立放置，不复制数据库账户和服务日志。
    archive = snapshot(rt.mydb)
    vault = rt.dir/"credential-versions"
    secrets_to_check = [*api_keys, new_token, "test-mcp-credential", (rt.dir/"vault.key").read_text()]
    for value in secrets_to_check:
        assert value.encode() not in archive
        assert all(value.encode() not in (vault/name).read_bytes() for name in refs)
        assert value not in rt.log.read_text()
    (bundle/"snapshot.sql").write_bytes(archive)
    (bundle/"snapshot.sql").chmod(0o600)
    shutil.copytree(vault, bundle/"credential-versions")
    shutil.copy2(rt.dir/"vault.key", bundle/"key")
    shutil.copy2(rt.dir/"model.json", bundle/"model.json")
    return dict(generation=frozen["generation"], tables=frozen["tables"], source=ensure_database_server()[0],
                agent=lab.agent, release=lab.release, request=rid, attempt=attempt, pending=pending, server=service["id"],
                rows=sha256(archive).hexdigest(), sequence=watermarks(rt.mydb),
                historical=historical, references=len(refs))


def restore(bundle, note):
    # spawn 子进程中的 mysql_support 启动全新 MySQL 容器，不共享源容器文件系统和账号。
    lab = Lab(seed=False)
    try:
        rt = lab.rt
        rt.log.touch()
        cfg = rt.dir/"mysql.json"
        db = config(cfg, note["generation"])
        assert ensure_database_server()[0] != note["source"]
        assert dbsql("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE()", db).strip() == "0"
        assert job(cfg, "init")[-1]["tables"] == note["tables"]
        dbsql((bundle/"snapshot.sql").read_text(), db)
        assert sha256(snapshot(db)).hexdigest() == note["rows"]
        restored = watermarks(db)
        assert restored["quality_commands"] < note["sequence"]["quality_commands"]
        for table, threshold in note["sequence"].items():
            assert restored[table] <= threshold
            if restored[table] < threshold:
                dbsql(f"ALTER TABLE {table} AUTO_INCREMENT={threshold}", db)
        assert watermarks(db) == note["sequence"]
        assert dbsql("SELECT write_mode FROM helm_write_authority", db).strip() == "frozen"

        # 分别缺少私有目录、密钥错误、只丢失旧版本。均要求激活失败并维持停写。
        def reject():
            job(cfg, "activate", expect="CREDENTIAL_UNAVAILABLE")
            assert dbsql("SELECT write_mode FROM helm_write_authority", db).strip() == "frozen"

        reject()
        vault = rt.dir/"credential-versions"
        shutil.copytree(bundle/"credential-versions", vault)
        reject()
        shutil.copy2(bundle/"key", rt.dir/"vault.key")
        historical = vault/note["historical"]
        held = rt.dir/"missing-history"
        historical.rename(held)
        reject()
        held.rename(historical)
        check = job(cfg, "check")[-1]
        assert check["tables"] == note["tables"] and check["businessWrite"] and check["mode"] == "frozen"
        lab.agent, lab.release = note["agent"], note["release"]
        # 在交接写入权前先用只读角色核验原记录，任一失败都不能启动任务消费者。
        attach(rt, cfg, "verify")
        rt.start()
        code, health = rt.api("GET", "/health")
        assert code == 200 and health["readReady"] and not health["writeReady"]
        detail = lab.call("GET", "/requests/"+note["request"])
        assert detail["request"]["releaseId"] == lab.release
        assert [c["attemptId"] for c in detail["calls"] if c["type"] == "mcp"] == [note["attempt"]]
        old = note["pending"]
        assert rt.snap(old["run"])["pendingApproval"]["approvalId"] == old["approval"]
        code, denied = rt.decide(old["run"], old["approval"], "approve")
        assert code == 503 and denied["error"]["code"] == "DATABASE_READ_ONLY"
        rt.end()
        assert sha256(snapshot(db)).hexdigest() == note["rows"]
        assert job(cfg, "activate")[-1]["mode"] == "serving"
        attach(rt, cfg)
        rt.start()
        assert rt.api("GET", "/health")[1]["writeReady"]
        assert rt.decide(old["run"], old["approval"], "approve")[0] == 200
        assert rt.wait(old["run"])["outputs"][0]["text"] == "v1"
        assert rt.node(old["run"], "p")["output"]["apiCall"]["revision"] == 1
        code, current = rt.api("POST", "/http-apis/"+old["asset"]+"/debug", dict(revision=2, values={"order":"B1024"}))
        assert code == 200 and current["ok"] and current["mapped"]["state"] == "v2"
        # 恢复机默认指向另一回环端口，稳定版不会沿用错误的模型服务。
        mismatch = lab.wait(lab.turn("调用 echo")["runId"])
        reason = mismatch["request"].get("error", {}).get("code")
        assert reason == "MODEL_CONFIG_CHANGED" and not lab.model.posts, reason
        assert not any(c["type"] == "mcp" for c in mismatch["calls"])
        rt.write_config(json.loads((bundle/"model.json").read_text()))
        run, attempt = invoke_pinned(lab, note["server"])
        assert run != note["request"] and attempt != note["attempt"]
        assert scalar(lab, "SELECT COUNT(*) FROM quality_commands WHERE store_seq=4096") == "1"
        return dict(separateServers=True, frozenSnapshot=True, equalRowDigest=True, tables=check["tables"],
                    sequences=len(note["sequence"]), restoredCommandSequence=note["sequence"]["quality_commands"],
                    resolvedCredentials=note["references"], denied=["missingVault", "wrongKey", "missingHistoricalMcp"],
                    modelMismatch=reason, historicalRequest=True, readOnlyWrite=503, resumedApproval=True,
                    apiRevisions=[1, 2], stableMcpRevision=1)
    finally:
        lab.__exit__(None, None, None)


def run():
    with tempfile.TemporaryDirectory(prefix="helm-restore-") as base, closing(AuthoringFixture()) as tool, \
            authenticated_api() as (url, keys, calls), isolated() as source:
        note = prepare(source, tool, url, keys, secrets.token_hex(24), Path(base))
        assert len(tool.calls) == 1 and not calls
        with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
            result = pool.submit(restore, Path(base), note).result(timeout=180)
        assert len(tool.calls) == 2 and calls == [1, 2]
        assert scalar(source, "SELECT write_mode FROM helm_write_authority") == "frozen"
        assert sha256(snapshot(source.rt.mydb)).hexdigest() == note["rows"]
        assert watermarks(source.rt.mydb) == note["sequence"]
        return dict(result, sourceUnchanged=True)


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, sort_keys=True))

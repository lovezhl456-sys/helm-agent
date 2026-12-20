"""在回环端口运行隔离画布。不在模块导入时启动服务器。"""
import argparse
from contextlib import ExitStack, closing
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import signal
import sys
from urllib.parse import urlsplit

from tests.paths import FIXTURES
from tests.support.desktop.assets import asset_path
from tests.support.runtime_support import Mock, Runtime


def setup(args, stack, model_factory):
    """每次启动都有自己的运行库。模型、应用和站点按初始化的逆序关闭。"""
    if args.team_experiment:
        from tests.support.quality.quality_support import Lab
        from tests.support.quality.experiments import create

        lab = stack.enter_context(Lab())
        experiment, _ = create(lab, "user_hash", [{"targetBps": 100}, {"targetBps": 10000}])
        runtime = lab.rt
        runtime.end()
        args.experiment = {"agentId": lab.agent, "experimentId": experiment}
    else:
        if args.authoring:
            from tests.support.authoring_fixture import AuthoringFixture
            model_factory = AuthoringFixture
        elif args.agent:
            from tests.support.agent_workspace import Models
            model_factory = Models
        mock = stack.enter_context(closing(model_factory()))
        runtime = stack.enter_context(closing(Runtime(args.service, mock)))

    runtime.mock.delay = .32
    if args.team:
        # 固定口令只供隔离夹具。文件仅允许本次测试用户读取。
        bootstrap = runtime.dir / "fixture-team-bootstrap"
        bootstrap.write_text("fixture-only-local-team-browser-013-abcdef")
        bootstrap.chmod(0o600)
        runtime.extra_env["MODEL_UI_TEAM_BOOTSTRAP_FILE"] = str(bootstrap)
    if args.catalog_journey:
        from tests.support.catalog.vectors import ENCODER
        runtime.extra_env["MODEL_UI_KNOWLEDGE_RUNTIME"] = str(ENCODER)
    runtime.start(timing=True)
    return runtime


def seed_catalog(args, runtime):
    if args.catalog_journey:
        from tests.support.catalog.catalog_journey_fixture import populate
        args.journey = populate(runtime)
    elif args.pickers:
        from tests.support.catalog.catalog_picker_fixture import populate
        populate(runtime)
        if args.mysql_catalog:
            from tests.support.catalog.catalog_scale_snapshot import snapshot
            from tests.support.mysql_support import enable
            source = runtime.dir / "catalog-scale.sqlite"
            snapshot(runtime, source)
            enable(runtime, source)
            runtime.start()
    elif args.directory:
        from tests.support.catalog.catalog_fixture import populate
        populate(runtime)
    elif args.catalog:
        from types import SimpleNamespace
        from tests.support.catalog.directory import seed_directory
        from tests.support.catalog.chunks import seed
        seed_directory(runtime)
        response, library = runtime.api("POST", "/knowledge-bases", {"name": "售后规则"})
        assert response == 201
        seed(SimpleNamespace(rt=runtime), library["id"])


class Hub(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def reply(self, status, payload, kind):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        if getattr(self, "test_cookie", None):
            self.send_header("Set-Cookie", self.test_cookie)
            self.test_cookie = None
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def reply_json(self, data):
        self.reply(200, json.dumps(data, ensure_ascii=False).encode(), "application/json")

    def do_GET(self):
        runtime = self.server.runtime
        args = self.server.args
        path = urlsplit(self.path).path
        if path.startswith("/api/"):
            return self.proxy()
        if path == "/fixture/catalog-journey" and args.catalog_journey:
            return self.reply_json(args.journey)
        if path == "/fixture/team-experiment" and args.team_experiment:
            return self.reply_json(args.experiment)
        if path == "/fixture/refund":
            return self.reply(200, (FIXTURES / "wire-lab-refund.json").read_bytes(), "application/json")
        if path == "/fixture/counts" and args.authoring:
            return self.reply_json({"model": len(runtime.mock.rounds), "tools": len(runtime.mock.calls)})
        if path == "/fixture/authoring" and args.authoring:
            return self.reply_json({"endpoint": runtime.mock.url + "/mcp"})
        if path == "/fixture/commits":
            return self.reply(200, (runtime.dir / "commits.tsv").read_bytes(), "text/plain")
        if path == "/":
            return self.reply(200, b'<link rel="icon" href="data:,"><a href="/practice/model-ui/">Model UI</a>', "text/html")
        item = asset_path(path)
        if item is None:
            return self.reply(404, b"", "text/plain")
        self.reply(200, item.read_bytes(), mimetypes.guess_type(item.name)[0] or "application/octet-stream")

    def proxy(self):
        runtime = self.server.runtime
        headers_allowed = {
            "content-type", "cookie", "last-event-id", "idempotency-key", "x-preflight", "x-external-consent"
        }
        conn = http.client.HTTPConnection("127.0.0.1", runtime.port, timeout=12)
        try:
            data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            headers = {k: v for k, v in self.headers.items() if k.lower() in headers_allowed}
            if self.headers.get("Origin") == f"http://127.0.0.1:{self.server.server_port}":
                headers["Origin"] = runtime.origin
            body = data if self.command in ("POST", "PUT", "PATCH", "DELETE") else None
            conn.request(self.command, self.path, body=body, headers=headers)
            response = conn.getresponse()
            self.test_cookie = response.getheader("set-cookie")
            if not response.getheader("content-type", "").startswith("text/event-stream"):
                return self.reply(response.status, response.read(), response.getheader("content-type", "application/json"))
            self.send_response(response.status)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            while line := response.readline():
                self.wfile.write(line)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        finally:
            conn.close()

    do_POST = do_PUT = do_PATCH = do_DELETE = proxy


def main(model_factory=Mock):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("service", nargs="?", default="deploy/java-test-service.sh")
    for flag in ("team", "team-experiment", "authoring", "agent", "catalog-journey",
                 "pickers", "mysql-catalog", "directory", "catalog"):
        parser.add_argument("--" + flag, action="store_true")
    args = parser.parse_args()
    if args.team_experiment and not args.team:
        parser.error("--team-experiment 需要 --team")
    if args.catalog_journey and not args.agent:
        parser.error("--catalog-journey 需要 --agent")

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    with ExitStack() as stack:
        runtime = setup(args, stack, model_factory)
        seed_catalog(args, runtime)
        server = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Hub))
        server.runtime = runtime
        server.args = args
        print(json.dumps({"port": server.server_port}), flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()

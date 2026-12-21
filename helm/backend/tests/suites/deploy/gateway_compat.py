"""用固定历史提交和真实 Nginx 验证双向升级。只启动临时回环端口，不读取本机站点。"""
from contextlib import contextmanager
import http.client
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from tests.paths import HELM
from tests.support.runtime_support import free_port


LEGACY = "9fa1705ecce5f236495393d4a47632961de1510b"
MOVED = "8cfaeb7a58e091c9c96c8f18a6c343155630662f"
OLD_PATH = "model-ui.js"
NEW_PATH = "shared/model/model-ui.js"


def source(revision, path):
    if revision == "current":
        return (HELM / path).read_bytes()
    return subprocess.check_output(["git", "show", f"{revision}:helm/{path}"], cwd=HELM)


def fetch(port, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request("GET", "/practice/model-ui/" + path + "?v=previous")
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


@contextmanager
def gateway(directory, revision):
    port, backend = free_port(), free_port()
    while port == backend:
        backend = free_port()
    # 只替换监听及上游地址，保留各版本原始 location、rewrite 和错误处理。
    config = source(revision, "deploy/gateway.conf").decode()
    config = config.replace("listen 8080;", f"listen 127.0.0.1:{port};")
    config = config.replace("set $static_host frontend;", "set $static_host 127.0.0.1;")
    config = config.replace("$static_host:80", f"$static_host:{backend}")
    assert "listen 8080;" not in config and f"listen 127.0.0.1:{port};" in config
    conf = directory / "nginx.conf"
    conf.write_text("""
worker_processes 1;
error_log stderr warn;
pid server.pid;
events { worker_connections 64; }
http {
    access_log off;
    client_body_temp_path body;
    proxy_temp_path proxy;
    fastcgi_temp_path fastcgi;
    scgi_temp_path scgi;
    uwsgi_temp_path uwsgi;
    server { listen 127.0.0.1:%d; root html; log_not_found off; }
    %s
}
""" % (backend, config))
    instance = subprocess.Popen(["nginx", "-p", str(directory) + "/", "-c", str(conf),
                                 "-e", "stderr", "-g", "daemon off;"])
    try:
        limit = time.monotonic() + 5
        while True:
            if instance.poll() is not None or time.monotonic() > limit:
                raise RuntimeError("临时网关未能启动")
            try:
                if fetch(port, "ready.txt") == (200, b"ready"):
                    break
            except ConnectionRefusedError:
                pass
            time.sleep(.025)
        yield port
    finally:
        instance.terminate()
        instance.wait(timeout=8)


def check(gateway_version, frontend_version):
    with tempfile.TemporaryDirectory(prefix="helm-gateway-") as folder:
        directory = Path(folder)
        root = directory / "html"
        path = OLD_PATH if frontend_version == LEGACY else NEW_PATH
        script = source(frontend_version, "frontend/" + path)
        (root / path).parent.mkdir(parents=True)
        (root / path).write_bytes(script)
        (root / "ready.txt").write_bytes(b"ready")
        if frontend_version == "current":
            # 兼容地址仅在镜像装配时生成。镜像作业还会实际读取两个地址的摘要。
            dockerfile = (HELM / "deploy/frontend.Dockerfile").read_text()
            assert f"RUN ln /usr/share/nginx/html/{NEW_PATH} /usr/share/nginx/html/{OLD_PATH}" in dockerfile
            (root / OLD_PATH).hardlink_to(root / NEW_PATH)
        with gateway(directory, gateway_version) as port:
            for url in (OLD_PATH, NEW_PATH):
                status, body = fetch(port, url)
                assert (status, body) == (200, script), (gateway_version, frontend_version, url, status)
            assert fetch(port, "missing-model-ui.js")[0] == 404
        print("网关", gateway_version[:8], "前端", frontend_version[:8], "两个脚本地址内容一致")


if __name__ == "__main__":
    if not __debug__ or not shutil.which("nginx"):
        raise SystemExit("需要本机 nginx 和启用断言的 Python。")
    for previous in (LEGACY, MOVED):
        check(previous, "current")
        check("current", previous)
    check("current", "current")

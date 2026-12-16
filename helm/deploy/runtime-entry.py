"""Linux 单实例入口。仅创建私有根时使用特权，主服务与函数进程随后使用两个不可切回的非特权用户。"""
import ctypes
import json
import os
import resource
import selectors
import signal
import socket
import struct
import subprocess
import sys
import threading
import time

ROOT = "/opt/helm-jail"
ADDRESS = "/tmp/helm-jep.sock"
JRE = "/opt/java/openjdk"
JAVA = JRE + "/bin/java"
JEP = "/usr/local/lib/python3.12/site-packages/jep"
WORKER = [JAVA, "-Xms16m", "-Xmx64m", "-XX:ActiveProcessorCount=1", "-XX:-UsePerfData",
          "-XX:+UseSerialGC", "-XX:+DisableAttachMechanism", "-Djava.io.tmpdir=/tmp",
          "-Duser.home=/tmp", "-Dfile.encoding=UTF-8", "-cp",
          "/opt/function/worker.jar:" + JEP + "/jep-4.4.0.jar",
          "local.modelui.function.FunctionWorker", JEP + "/libjep.so"]
ENV = {"LD_LIBRARY_PATH": f"/usr/local/lib:{JRE}/lib:{JRE}/lib/server", "HOME": "/tmp",
       "OPENBLAS_NUM_THREADS": "1", "PYTHONHOME": "/usr/local", "PYTHONDONTWRITEBYTECODE": "1",
       "MALLOC_ARENA_MAX": "2", "LANG": "C.UTF-8"}
SLOTS = threading.BoundedSemaphore(2)
LIMIT = 96 * 1024
DEADLINE = 8
PAGE = os.sysconf("SC_PAGE_SIZE")
LIBC = ctypes.CDLL(None, use_errno=True)
NULL = open(os.devnull, "wb")
PROBE = """
def main(data):
    import os, sys, pandas, numpy, socket
    if sys.version_info[:3] != (3,12,13) or numpy.__version__ != '2.2.4' or pandas.__version__ != '2.2.3':
        return False
    try:
        socket.socket()
    except PermissionError:
        return os.getuid()==10002 and not os.path.exists('/proc') and not os.path.exists('/app')
    return False
"""


def _drop(uid):
    os.setgroups([])
    os.setresgid(uid, uid, uid)
    os.setresuid(uid, uid, uid)
    if os.getresuid() != (uid, uid, uid) or os.getresgid() != (uid, uid, uid):
        raise PermissionError("无法切换服务用户")


def _worker(proc, payload):
    end = time.monotonic() + DEADLINE
    child = subprocess.Popen(WORKER, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=NULL, env=ENV, close_fds=True, start_new_session=True)
    try:
        with selectors.DefaultSelector() as events:
            os.set_blocking(child.stdin.fileno(), False)
            events.register(child.stdout, selectors.EVENT_READ)
            events.register(child.stdin, selectors.EVENT_WRITE)
            data = memoryview(payload)
            result = bytearray()
            while child.poll() is None:
                if time.monotonic() >= end:
                    return b"TIME"
                # 只在监督进程保留 proc 目录句柄。子进程没有任何外部文件或套接字描述符。
                try:
                    fd = os.open(f"{child.pid}/statm", os.O_RDONLY, dir_fd=proc)
                    with os.fdopen(fd, "rb") as status:
                        if int(status.read(256).split()[1]) * PAGE > 512 * 1024 * 1024:
                            return b"MEMORY"
                except FileNotFoundError:
                    pass
                for key, _ in events.select(.02):
                    stream = key.fileobj
                    if stream is child.stdin:
                        try:
                            n = os.write(stream.fileno(), data)
                            data = data[n:]
                        except BrokenPipeError:
                            data = data[:0]
                        if not data:
                            events.unregister(stream)
                            stream.close()
                    else:
                        block = os.read(stream.fileno(), LIMIT + 1)
                        if not block:
                            events.unregister(stream)
                        result.extend(block)
                        if len(result) > LIMIT:
                            return b"OUTPUT"
            result.extend(child.stdout.read(LIMIT + 1))
            if len(result) > LIMIT:
                return b"OUTPUT"
            if child.returncode in (-signal.SIGKILL, -signal.SIGXCPU):
                return b"TIME"
            return b"OK " + result if child.returncode == 0 else b"UNAVAILABLE"
    finally:
        if child.poll() is None:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        child.wait()
        child.stdin.close()
        child.stdout.close()


def _read(client, size):
    stream = bytearray()
    while len(stream) < size:
        chunk = client.recv(size - len(stream))
        if not chunk:
            raise ConnectionError("请求不完整")
        stream.extend(chunk)
    return stream


def _handle(client, proc):
    with client:
        try:
            client.settimeout(2)
            _, uid, _ = struct.unpack("3i", client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if uid != 10001:
                return
            size, = struct.unpack("!I", _read(client, 4))
            if not size:
                client.sendall(b"READY")
            elif size > 2 * 1024 * 1024:
                client.sendall(b"INPUT")
            elif not SLOTS.acquire(blocking=False):
                client.sendall(b"BUSY")
            else:
                try:
                    reply = _worker(proc, _read(client, size))
                    client.sendall(reply)
                finally:
                    SLOTS.release()
        except (OSError, ValueError):
            return


def _serve(sock, status):
    os.environ.clear()
    proc = os.open("/proc", os.O_DIRECTORY | os.O_RDONLY | os.O_CLOEXEC)
    os.chroot(ROOT)
    os.chdir("/")
    _drop(10002)
    if not os.statvfs("/").f_flag & os.ST_RDONLY:
        raise PermissionError("函数根目录非只读")
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NPROC, (64, 64))
    result = _worker(proc, json.dumps({"input": {}, "code": PROBE}).encode())
    if not result.startswith(b"OK ") or not json.loads(result[3:]).get("result"):
        raise RuntimeError("函数环境、包版本或隔离自检失败")
    sock.listen(8)
    os.write(status, b"1")
    os.close(status)
    while True:
        client, _ = sock.accept()
        threading.Thread(target=_handle, args=(client, proc), daemon=True).start()


def _start():
    if LIBC.prctl(38, 1, 0, 0, 0):
        raise PermissionError("无法锁定进程权限")
    # 入口不在可写私有数据卷内，权限固定为 root:10001。标准服务账号只能连接此套接字。
    with socket.socket(socket.AF_UNIX) as sock:
        os.setegid(10001)
        os.umask(0o117)
        sock.bind(ADDRESS)
        os.setegid(0)
        os.umask(0o077)
        reader, writer = os.pipe()
        if not os.fork():
            os.close(reader)
            try:
                _serve(sock, writer)
            except Exception:
                print("函数运行环境不可用，已禁止执行。", file=sys.stderr, flush=True)
            os._exit(1)
        os.close(writer)
        _drop(10001)
        ready = os.read(reader, 1)
        os.close(reader)
        return ready == b"1"


def main():
    available = _start()
    if sys.argv[1:] == ["self-check"]:
        # 环境核查只接受内置命令，不执行用户参数。
        emitted = subprocess.run(["/opt/knowledge/python/bin/python", "-I", "/opt/knowledge/encode.py"],
                                 input=json.dumps(["换货应该联系谁"]).encode(), stdout=subprocess.PIPE, timeout=45)
        import base64
        encoded = emitted.returncode == 0 and len(base64.b64decode(json.loads(emitted.stdout)[0])) == 512 * 4
        print(json.dumps({"jepIsolated": available, "encoder512": encoded, "apiUid": os.getuid()}))
        return 0 if available and encoded else 1
    os.execv(JAVA, [JAVA, "-Duser.home=/tmp", "-Djna.boot.library.path=/opt/native", "-Djna.nounpack=true",
                    "-Dorg.sqlite.lib.path=/opt/native", "-jar", "/app/model-ui-service.jar", *sys.argv[1:]])


if __name__ == "__main__":
    sys.exit(main())

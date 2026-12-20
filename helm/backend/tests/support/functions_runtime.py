"""从 Spring Boot 函数接口验证真实 Jep、Seatbelt 和进程隔离。"""
from tests.paths import BACKEND
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
import socket
import sys

from tests.support.runtime_support import Runtime


def verify(binary):
    runtime = Runtime(binary)
    runtime.extra_env["MODEL_UI_FUNCTION_RUNTIME"] = str(
        BACKEND / "target/function-jep"
    )
    sample = runtime.dir / "fixture-token"
    sample.write_text("isolated-test-value")
    empty = {"type": "object", "properties": {}}

    def call(code, input_=None, properties=None):
        draft = {"name": "Jep 隔离测试", "code": code, "outputSchema": empty,
                 "inputSchema": {"type": "object", "properties": properties or {}}}
        return runtime.api("POST", "/functions/test", {"draft": draft, "input": input_ or {}})

    try:
        runtime.start()
        status, env = runtime.api("GET", "/functions/runtime")
        assert status == 200 and env["available"] and env["engine"] == "jep", env
        refund = call(
            "import pandas as pd\n"
            "import jep\n"
            "def main(inputs):\n"
            "    values = pd.Series([20, 30, 10])\n"
            "    return {'amount': int(values.iloc[:2].sum())}",
        )
        assert refund[0] == 200 and refund[1]["result"] == {"amount": 50}, refund
        denied = call(
            "def main(inputs):\n    return {'value': open(inputs['file']).read()}",
            {"file": str(sample)}, {"file": {"type": "string"}},
        )
        assert denied[0] == 422 and "Permission" in str(denied[1]), denied
        ok = call(
            "def main(inputs):\n"
            "    from pathlib import Path\n"
            "    Path('note').write_text('hello')\n"
            "    return {'value': Path('note').read_text(), 'dir': str(Path.cwd())}",
        )
        assert ok[0] == 200 and ok[1]["result"]["value"] == "hello", ok
        separate = call(
            "def main(inputs):\n"
            "    from pathlib import Path\n"
            "    return {'isolated': str(Path.cwd()) != inputs['dir'] and not Path('note').exists()}",
            {"dir": ok[1]["result"]["dir"]}, {"dir": {"type": "string"}},
        )
        assert separate[0] == 200 and separate[1]["result"] == {"isolated": True}, separate
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            net = call(
                "def main(inputs):\n"
                "    import socket\n"
                "    socket.create_connection(('127.0.0.1', inputs['port']), 1)\n"
                "    return {}",
                {"port": listener.getsockname()[1]}, {"port": {"type": "integer"}},
            )
        assert net[0] == 422 and "Permission" in str(net[1]), net

        barrier = Barrier(3)

        def parallel():
            barrier.wait(timeout=4)
            return call(
                "def main(inputs):\n"
                "    import os, time\n"
                "    time.sleep(2)\n"
                "    return {'pid': os.getpid()}",
            )

        with ThreadPoolExecutor(max_workers=3) as pool:
            responses = list(pool.map(lambda _: parallel(), range(3)))
        ids = {body["result"]["pid"] for status, body in responses if status == 200}
        busy = [body["error"]["code"] for status, body in responses if status == 429]
        assert len(ids) == 2 and busy == ["FUNCTION_BUSY"], responses
        stopped = call("def main(inputs):\n    import os\n    os._exit(7)")
        assert stopped[0] == 503 and stopped[1]["error"]["code"] == "FUNCTION_RUNTIME_UNAVAILABLE", stopped
        healthy = call("def main(inputs): return {'ready': True}")
        assert healthy[0] == 200 and healthy[1]["result"] == {"ready": True}, healthy
        print("Jep pandas 结果 50，凭据文件和网络隔离，调用目录独立，两路不同 PID 并发，子进程异常退出后仍能执行。")
    finally:
        runtime.close()


if __name__ == "__main__":
    verify(sys.argv[1] if len(sys.argv) > 1 else "deploy/java-test-service.sh")

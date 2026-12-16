import contextlib
import json
import os
import resource
import sys
import traceback


sys.dont_write_bytecode = True
resource.setrlimit(resource.RLIMIT_CPU, (5, 6))
resource.setrlimit(resource.RLIMIT_FSIZE, (8 * 1024 * 1024, 8 * 1024 * 1024))
resource.setrlimit(resource.RLIMIT_NOFILE, (48, 48))
try:
    request = json.loads(request_json)
    code = compile(request["code"], "<function>", "exec")
    if request.get("check"):
        import ast

        tree = ast.parse(request["code"])
        if not any(isinstance(node, ast.FunctionDef) and node.name == "main" for node in tree.body):
            raise ValueError("需要定义 def main(inputs)")
        reply = {"ok": True}
    else:
        scope = {"__name__": "__function__"}
        # Linux 只读函数根目录不提供宿主设备，普通输出直接丢弃。
        class Sink:
            def write(self, text):
                return len(text)
            def flush(self):
                pass

        with contextlib.redirect_stdout(Sink()), contextlib.redirect_stderr(Sink()):
            exec(code, scope)
            result = scope["main"](request["input"])
        reply = {"ok": True, "result": result}
    reply_json = json.dumps(reply, allow_nan=False)
except BaseException as error:
    frames = traceback.extract_tb(error.__traceback__)
    line = getattr(error, "lineno", None) or next(
        (frame.lineno for frame in reversed(frames) if frame.filename == "<function>"), None
    )
    reply_json = json.dumps({
        "ok": False,
        "message": type(error).__name__ + " " + str(error)[:450],
        "line": line,
    })

"""发布前读取 Git 暂存区的完整文件，拒绝本机信息、运行回执和私有配置。"""
import json
import re
from runpy import run_path
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[2]
input_findings = run_path(str(ROOT / "helm/backend/deploy/ci_inputs.py"))["findings"]

PRIVATE_OUTPUT = re.compile(
    r"(^|/)(?:release\.json|\.env|[^/]*\.(?:dump|har|trace|zip|tgz|gz|tar|jks)|"
    r"(?:outputs?|secrets|playwright-report|test-results|evidence|\.playwright-mcp)/.*)$|"
    r"^helm/backend/specs/.*(?:live|evidence|production|receipt).*\.(?:json|md)$", re.I)
PERSONAL = re.compile(r"(?i)/(?:users|home)/[a-z0-9_.-]+/|[a-z]:[\\/]users[\\/][^\\/]+[\\/]|/private/var/folders/[a-z0-9]")
CONTACT = re.compile(r"(?i)(?<![\w.+-])[\w.+-]+@([a-z0-9.-]+\.[a-z]{2,})\b")
TEST_DOMAINS = ("example.com", "example.net", "example.org", "users.noreply.github.com")
RECEIPT = re.compile(r"\b(?:resp_|chatcmpl-|asst_|thread_|call_)[a-zA-Z0-9_-]{18,}\b")
MODEL_SAMPLE = "helm/backend/deploy/model.example.json"


def problems(name, data):
    yield from input_findings(name, data)
    if PRIVATE_OUTPUT.search(name):
        yield "本地制品或运行证据"
    if b"\0" in data:
        yield "二进制文件需另行审查"
        return
    try:
        text = unquote(data.decode("utf-8"))
    except UnicodeError:
        yield "只接受可审查的 UTF-8 文本"
        return
    if PERSONAL.search(text):
        yield "个人主目录"
    if any(d.lower() not in TEST_DOMAINS and not d.lower().endswith((".invalid", ".test", ".example"))
           for d in CONTACT.findall(text)):
        yield "联系地址需要复核"
    if RECEIPT.search(text):
        yield "疑似外部运行回执"
    if name == MODEL_SAMPLE:
        try:
            config = json.loads(data)
            providers = config["providers"]
            if (not isinstance(providers, dict) or not providers or set(config) != {"providers", "default_model"}
                    or any(set(item) - {"api_key", "base_url", "proxy_url", "models", "json_mode", "stream_tools"}
                           or not isinstance(item.get("stream_tools", False), bool)
                           or item.get("api_key") != "" or item.get("proxy_url") is not None
                           or item["base_url"] not in ("https://api.deepseek.com", "https://api.openai.com/v1",
                                                       "https://dashscope.aliyuncs.com/compatible-mode/v1")
                           for item in providers.values())):
                yield "模型样例只允许公开服务地址、空密钥与空代理"
        except (TypeError, AttributeError, ValueError, KeyError):
            yield "模型样例结构无效"


def check():
    entries = subprocess.check_output(["git", "ls-files", "--stage", "-z"], cwd=ROOT).split(b"\0")
    seen, rejected = set(), 0
    with subprocess.Popen(["git", "cat-file", "--batch"], cwd=ROOT, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as batch:
        for record in filter(None, entries):
            meta, path = record.split(b"\t", 1)
            mode, oid, stage = meta.split()
            name = path.decode("utf-8")
            seen.add(name)
            if mode not in (b"100644", b"100755") or stage != b"0":
                errors = ["不能包含链接、子仓或未合并输入"]
            else:
                batch.stdin.write(oid + b"\n")
                batch.stdin.flush()
                found, kind, size = batch.stdout.readline().split()
                if found != oid or kind != b"blob":
                    raise ValueError("Git 文件对象不可读")
                raw = batch.stdout.read(int(size))
                if len(raw) != int(size) or batch.stdout.read(1) != b"\n":
                    raise ValueError("Git 文件对象不完整")
                errors = list(problems(name, raw))
            if errors:
                rejected += 1
                print(repr(name), "、".join(errors))
        batch.stdin.close()
    if batch.returncode or MODEL_SAMPLE not in seen or not seen:
        raise SystemExit("Git 输入不完整")
    print(f"已核对 {len(seen)} 个 Git 文件，有 {rejected} 个文件需要复核。")
    return int(rejected > 0)


if __name__ == "__main__":
    sys.exit(check())

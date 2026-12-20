"""校验本次 Git 检出的输入。只输出命中的仓库路径与规则名，不打印敏感内容。"""
from pathlib import Path
import re
import subprocess

REPO = Path(__file__).resolve().parents[3]
SCOPE = [".gitignore", ".dockerignore", "AGENTS.md", "README.md", "SECURITY.md", ".github/workflows", "helm"]
PRIVATE = re.compile(
    r"(^|/)(?:\.env(?!\.example$)(?:\..*)?|model\.json|mysql\.json|sources\.json|vault\.key|id_rsa|id_ed25519|"
    r"\.npmrc|\.netrc|[^/]+\.(?:pem|key|p12|pfx|pkcs12|sqlite3?|db|log|jar)(?:[.-].*)?|"
    r"(?:\.aws|\.ssh|\.m2|target|node_modules|backups|\.venv)/.*)$|^helm/local/", re.I)
PATTERNS = {
    "私钥": re.compile(rb"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"),
    "访问令牌": re.compile(rb"(?<![\w-])(?:sk-(?:proj-)?[\w-]{20,}|gh[pousr]_[a-zA-Z0-9]{25,}|github_pat_[\w]{28,}|"
                          rb"AKIA[0-9A-Z]{16}|AIza[\w-]{35}|xox[baprs]-[\w-]{14,}|eyJ[\w-]+[.][\w-]+[.][\w-]{12,})"),
    "地址内嵌口令": re.compile(rb"""\b(?:https?|socks5|mysql)://[^/\s\[\]:"']{1,70}:[^/\s\\'"]{3,80}@"""),
}


def findings(name, raw):
    if PRIVATE.search(name):
        yield "私有配置、数据或构建目录"
    for label, rule in PATTERNS.items():
        if rule.search(raw):
            yield label


def git(*args):
    return subprocess.check_output(["git", *args], cwd=REPO)


def main():
    # 读取索引里的文件，避免编辑器里未暂存的替换掩盖将要交付的配置。
    entries = git("ls-files", "--stage", "-z", "--", *SCOPE).split(b"\0")
    hits, count = [], 0
    with subprocess.Popen(["git","cat-file","--batch"], cwd=REPO, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as batch:
        for entry in filter(bool, entries):
            meta, path = entry.split(b"\t", 1)
            mode, oid, stage = meta.split()
            name = path.decode()
            if mode not in (b"100644", b"100755") or stage != b"0":
                hits.append((name,"不支持链接或未合并输入"))
                continue
            batch.stdin.write(oid + b"\n")
            batch.stdin.flush()
            current, kind, size = batch.stdout.readline().split()
            raw = batch.stdout.read(int(size))
            if current != oid or kind != b"blob" or len(raw) != int(size) or batch.stdout.read(1)!=b"\n":
                raise RuntimeError("无法完整读取 Git 输入")
            count += 1
            hits.extend((name, rule) for rule in findings(name, raw))
        batch.stdin.close()
    if batch.returncode or not count:
        raise RuntimeError("Git 输入校验失败")
    for name, label in hits:
        print(f"{name!r}  {label}")
    if hits:
        raise SystemExit("请检查以上输入。输出未包含命中原文。")
    print("Git 输入检查通过，已检查文件数", count)


if __name__ == "__main__":
    main()

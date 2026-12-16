"""创建新环境所需的私有文件。已有目录一律保留，凭据不会出现在命令行、环境变量或输出中。"""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import socket
import sqlite3
import subprocess
import sys
from contextlib import closing

ROOT = Path(__file__).resolve().parents[1]


def write(path, data):
    if not isinstance(data, str):
        data = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    with path.open("x", encoding="utf-8") as stream:
        stream.write(data)
    # 挂载点内的 UID 与宿主不同。宿主上的所有祖先访问均经 0700 私有根，容器中以只读目录挂载。
    path.chmod(0o444)


def prepare(root, team=False):
    if root.exists():
        raise SystemExit("目标已存在，保留已有配置，请使用空的新路径。")
    os.umask(0o077)
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    for sub in ("mysql", "serving", "migrate", "verify", "input"):
        (root / sub).mkdir()
        (root / sub).chmod(0o755)
    passwords = {k: secrets.token_hex(32) for k in ("root", "schema", "serving", "verify")}
    generation = "helm-" + secrets.token_hex(12)
    for role in ("root", "schema"):
        write(root / "mysql" / role, passwords[role])
    # 官方入口直接读取 SQL。避免不同宿主的绑定挂载对 shell 文件执行位报告不一致。
    write(root / "mysql" / "accounts.sql", f"""
CREATE USER 'helm_app'@'%' IDENTIFIED BY '{passwords["serving"]}';
CREATE USER 'helm_viewer'@'%' IDENTIFIED BY '{passwords["verify"]}';
GRANT SELECT, INSERT, UPDATE, DELETE ON helm.* TO 'helm_app'@'%';
GRANT SELECT ON helm.* TO 'helm_viewer'@'%';
""")
    key = secrets.token_hex(32)
    for group, name, secret in (("migrate", "helm_schema", "schema"),
                                ("serving", "helm_app", "serving"),
                                ("verify", "helm_viewer", "verify")):
        path = root / group
        write(path / "mysql.json", dict(host="mysql", port=3306, database="helm", generation=generation,
                                        user=name, password=passwords[secret], sslMode="DISABLED"))
        write(path / "vault.key", key)
        if group != "migrate":
            write(path / "model.json", (ROOT / "backend/deploy/model.example.json").read_text())
            write(path / "sources.json", {})
    if team:
        write(root / "serving" / "team", secrets.token_urlsafe(42))
    print("已生成私有配置。请保持代次、数据库与密钥配套。")


def from_release(root, team=False):
    """检查新实例的边界后，再把本地镜像清单及可复用的启动参数存入私有目录。"""
    import release

    if not root.is_absolute() or root.exists() or root.is_symlink() or root.resolve().is_relative_to(ROOT.parent):
        raise SystemExit("请为新实例选择仓库外、尚不存在的绝对路径。")
    root = root.resolve()
    project = os.environ.get("COMPOSE_PROJECT_NAME", "")
    port = os.environ.get("HELM_PORT", "")
    if not re.fullmatch("[a-z0-9][a-z0-9_-]*", project) or not re.fullmatch("[1-9][0-9]{0,4}", port) or int(port) > 65535:
        raise SystemExit("请指定独立的 COMPOSE_PROJECT_NAME 和有效的 HELM_PORT。")
    if not release.MANIFEST.is_file():
        raise SystemExit("缺少发布清单。请先在干净的源码目录构建镜像。")
    label = "label=com.docker.compose.project=" + project
    if (release.docker("ps", "-aq", "--filter", label) or release.docker("volume", "ls", "-q", "--filter", label)
            or any(name in {project + "_private_data", project + "_mysql_data"}
                   for name in release.docker("volume", "ls", "-q").splitlines())):
        raise SystemExit("已有同名容器或数据卷，拒绝初始化。")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", int(port)))
    raw = release.MANIFEST.read_bytes()
    manifest = json.loads(raw)
    env = {"COMPOSE_PROJECT_NAME": project, "COMPOSE_FILE": str(ROOT / "compose.yaml"),
           "HELM_PORT": port, "HELM_PRIVATE_DIR": str(root), "HELM_DB_ROLE": "serving",
           "HELM_TEAM_FILE": "/run/secrets/team" if team else "", "HELM_ALLOWED_ORIGINS": ""}
    for role in ("frontend", "backend", "nginx", "mysql"):
        image = manifest["images"][role]
        if role in ("frontend", "backend"):
            ref = manifest["tags"][role]
            if not re.fullmatch(r"[\w./-]+:[a-zA-Z0-9._-]+", ref):
                raise ValueError("应用镜像标签格式无效")
        else:
            ref = next((tag for tag in image["references"] if "@sha256:" in tag), None)
            if not ref:
                raise ValueError("缺少基础镜像固定摘要 " + role)
        if release.inspect_image(ref)["id"] != image["id"]:
            raise ValueError("镜像与清单不一致 " + role)
        env["HELM_" + role.upper() + "_IMAGE"] = ref
    subprocess.run([sys.executable, "-B", str(ROOT / "deploy/release.py"), "--strict"],
                   env={**os.environ, **env}, check=True)
    if release.MANIFEST.read_bytes() != raw:
        raise ValueError("核验期间清单已变更，请重新检查。")
    prepare(root, team)
    with (root / "env").open("x", encoding="utf-8") as profile:
        for key, value in env.items():
            profile.write(f"export {key}={shlex.quote(value)}\n")
    with (root / "release.json").open("xb") as target:
        target.write(raw)
    print("启动配置与镜像清单已保存，尚未启动服务。")


def snapshot(root, source):
    if not (root / "migrate/mysql.json").exists() or root.stat().st_mode & 0o077:
        raise SystemExit("需要已准备的私有目录（0700）。")
    dest = root / "input/source.sqlite"
    if dest.exists():
        raise SystemExit("当前目录已有快照，拒绝覆盖。")
    if not source.is_file():
        raise SystemExit("请选择独立的 SQLite 数据文件。")
    os.umask(0o077)
    staging = root / ("frozen-" + secrets.token_hex(8))
    with closing(sqlite3.connect(source.resolve().as_uri()+"?mode=ro", uri=True)) as old, closing(sqlite3.connect(staging)) as new:
        old.backup(new)
        if new.execute("PRAGMA integrity_check").fetchall() != [('ok',)] or new.execute("PRAGMA foreign_key_check").fetchone():
            raise SystemExit("源库完整性检查失败。")
        # 将副本封为单文件，原库及其日志文件保持原样。
        new.execute("PRAGMA journal_mode=DELETE")
    os.link(staging, dest)
    staging.unlink()
    dest.chmod(0o444)
    print("快照已封存，可执行只读预检和导入。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=Path(os.environ.get("HELM_PRIVATE_DIR", ROOT / "local")))
    parser.add_argument("--team", action="store_true", help="同时生成独立团队的首个管理员密钥")
    parser.add_argument("--snapshot", type=Path, help="只将已确认的源库快照写入已有私有目录")
    parser.add_argument("--from-release", action="store_true", help="为本机新实例核对已构建的镜像，创建配置和启动记录")
    options = parser.parse_args()
    if options.snapshot and (options.team or options.from_release):
        parser.error("--snapshot 只用于已准备的实例")
    if options.snapshot:
        snapshot(options.directory, options.snapshot)
    elif options.from_release:
        try:
            from_release(options.directory, options.team)
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            sys.exit("准备失败，请核对本地镜像、发布清单、端口占用及私有目录。")
    else:
        prepare(options.directory, options.team)


if __name__ == "__main__":
    main()

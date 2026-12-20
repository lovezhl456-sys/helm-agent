"""从待验收的 Spring Boot 包编译并运行事务边界探针，仅使用临时 SQLite 库。"""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile

from tests.paths import BACKEND


def extract_runtime(output):
    service = BACKEND / "target/model-ui-service.jar"
    if service.is_symlink() or not service.is_file():
        raise SystemExit("请先构建本次验收的后端服务包。")
    with zipfile.ZipFile(service) as archive:
        for entry in archive.namelist():
            if (entry.startswith("BOOT-INF/classes/") and entry.endswith((".class", ".sql"))) or (
                entry.startswith("BOOT-INF/lib/") and entry.endswith(".jar")
            ):
                archive.extract(entry, output)
    classes = output / "BOOT-INF/classes"
    if not (classes / "local/modelui/persistence/Db.class").is_file():
        raise SystemExit("服务包中缺少当前版本的事务实现，请检查构建版本。")
    return os.pathsep.join((str(output), str(classes), str(output / "BOOT-INF/lib/*")))


def invoke(tool, args, workspace):
    jdk = BACKEND / "target/java-toolchain/jdk/bin"
    executable = str(jdk / tool) if (jdk / tool).is_file() else tool
    # 不继承部署数据库、模型、代理、JAVA_TOOL_OPTIONS 或生产启动参数。
    env = {name: os.environ[name] for name in ("JAVA_HOME", "PATH", "LANG", "LC_ALL") if name in os.environ}
    env.update(HOME=str(workspace), TMPDIR=str(workspace))
    result = subprocess.run(
        [executable, *args], cwd=workspace, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60,
    )
    if result.returncode:
        # 编译器及 JVM 输出可能含本机路径。只保留探针行号方便定位。
        matches = re.findall(rb"BoundaryProbe\.java:(\d{1,5})", result.stdout)
        lines = "、".join(value.decode("ascii") for value in list(dict.fromkeys(matches))[:4])
        at = f"（BoundaryProbe.java 第 {lines} 行）" if lines else ""
        raise SystemExit(f"事务探针 {tool} 失败{at}，退出码 {result.returncode}。")


def run():
    try:
        with tempfile.TemporaryDirectory(prefix="helm-transaction-") as tmp:
            work = Path(tmp)
            cp = extract_runtime(work)
            probe = Path(__file__).resolve().with_name("BoundaryProbe.java")
            invoke("javac", ["-proc:none", "-encoding", "UTF-8", "-cp", cp, "-d", str(work), str(probe)], work)
            invoke("java", ["-cp", cp, "local.modelui.persistence.BoundaryProbe", str(work)], work)
    except (OSError, subprocess.TimeoutExpired, zipfile.BadZipFile):
        raise SystemExit("无法运行事务探针，请检查 JDK、服务包和临时目录。") from None
    print("事务事件通过。拒绝写入、观察器失败和业务异常均整体回滚，嵌套命令和跨库切换互不干扰，提交后只通知一次。")


if __name__ == "__main__":
    run()

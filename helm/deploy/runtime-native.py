"""预置当前架构的 JNI 库，运行时不必允许在临时目录执行文件。"""
import io
from pathlib import Path
import platform
import zipfile

arch = {"aarch64": "aarch64", "x86_64": "x86_64"}[platform.machine()]
paths = {"sqlite-jdbc-": f"org/sqlite/native/Linux/{arch}/libsqlitejdbc.so",
         "jna-": f"com/sun/jna/linux-{arch.replace('_','-')}/libjnidispatch.so"}
dest = Path("/opt/native")
dest.mkdir(exist_ok=True)
with zipfile.ZipFile("/app/model-ui-service.jar") as jar:
    for prefix, target in paths.items():
        [dependency] = [f for f in jar.namelist() if f.startswith("BOOT-INF/lib/" + prefix) and f.endswith(".jar")]
        with zipfile.ZipFile(io.BytesIO(jar.read(dependency))) as dep:
            (dest / Path(target).name).write_bytes(dep.read(target))

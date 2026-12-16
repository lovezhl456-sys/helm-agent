#!/bin/sh
# 制作函数专用的 CPython、Jep JNI 库和执行程序。
set -eu
base_dir=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
dest="$base_dir/target/function-jep"
export UV_CACHE_DIR="$base_dir/target/function-cache"
if [ -z "${JAVA_HOME:-}" ]; then
    if [ -x "$base_dir/target/java-toolchain/jdk/bin/javac" ]; then JAVA_HOME="$base_dir/target/java-toolchain/jdk"
    else JAVA_HOME=$(/usr/libexec/java_home); fi
fi
export JAVA_HOME
mkdir -p "$UV_CACHE_DIR"
pending=$(mktemp -d "$base_dir/target/function-build.XXXXXXXX")
trap 'rm -rf "$pending"' EXIT
jep_path=lib/python3.12/site-packages/jep
if [ ! -f "$dest/$jep_path/jep-4.4.0.jar" ] || [ ! -f "$dest/$jep_path/libjep.jnilib" ]; then
    if [ -e "$dest" ]; then echo 'Jep 运行环境不完整，请检查 target/function-jep' >&2; exit 1; fi
    uv_bin=${UV_BIN:-"$HOME/.local/bin/uv"}
    if [ ! -x "$uv_bin" ]; then uv_bin=$(command -v uv); fi
    runtime="$base_dir/target/function-python/bin/python3.12"
    if [ ! -x "$runtime" ]; then runtime=$("$uv_bin" python find --managed-python 3.12.13); fi
    runtime_dir=$("$runtime" -I -c 'import sys;print(sys.base_prefix)')
    mkdir "$pending/runtime"
    cp -R "$runtime_dir/." "$pending/runtime/"
    python="$pending/runtime/bin/python3.12"
    site="$pending/runtime/lib/python3.12/site-packages"
    if ! "$python" -I -c 'import pandas,numpy; assert (pandas.__version__,numpy.__version__)==("2.2.3","2.2.4")' 2>/dev/null; then
        "$uv_bin" pip install --only-binary=:all: --target "$site" --python "$python" 'pandas==2.2.3' 'numpy==2.2.4' 'python-dateutil==2.9.0.post0' 'pytz==2025.2' 'tzdata==2025.2' 'six==1.17.0'
    fi
    printf '%s\n' 'numpy==2.2.4' 'setuptools==84.2.1' > "$pending/build-constraints.txt"
    jep_archive="$UV_CACHE_DIR/jep-4.4.0.tar.gz"
    jep_hash=152e66e940ba4d17eebf04cdb973de25b1c5843612e51ebcbd4264065b806c8a
    if ! printf '%s  %s\n' "$jep_hash" "$jep_archive" | shasum -a 256 -cs 2>/dev/null; then
        curl -fSsL --retry 2 --max-time 240 -o "$pending/jep-4.4.0.tar.gz" 'https://files.pythonhosted.org/packages/f7/4f/e73ab939b0a7aa54c1c56e5425a51a8e6dd03e77e768341b62e5d6a67992/jep-4.4.0.tar.gz'
        printf '%s  %s\n' "$jep_hash" "$pending/jep-4.4.0.tar.gz" | shasum -a 256 -c
        mv "$pending/jep-4.4.0.tar.gz" "$jep_archive"
    fi
    "$uv_bin" pip install --no-deps --build-constraints "$pending/build-constraints.txt" --target "$site" --python "$python" "$jep_archive"
    test -f "$pending/runtime/$jep_path/jep-4.4.0.jar"
    test -f "$pending/runtime/$jep_path/libjep.jnilib"
    mv "$pending/runtime" "$dest"
fi
# Jep 构建时会记录 uv 安装目录。发行包使用自己的 libpython，并按加载位置解析。
bundled_python='@loader_path/../../../libpython3.12.dylib'
for library in "$dest/$jep_path/libjep.jnilib" "$dest/$jep_path/jep.cpython-312-darwin.so"; do
    linked_python=$(otool -L "$library" | sed -nE 's/^[[:space:]]+(.+\/libpython3\.12\.dylib) \(compatibility .*$/\1/p')
    test -n "$linked_python"
    if [ "$linked_python" != "$bundled_python" ]; then
        patched="$pending/$(basename "$library")"
        cp -p "$library" "$patched"
        install_name_tool -change "$linked_python" "$bundled_python" "$patched"
        codesign --force --sign - "$patched"
        mv "$patched" "$library"
    fi
done
mkdir "$pending/classes"
"$JAVA_HOME/bin/javac" --release 17 -encoding UTF-8 -cp "$dest/$jep_path/jep-4.4.0.jar" -d "$pending/classes" "$base_dir/src/function/FunctionWorker.java"
"$JAVA_HOME/bin/jar" --create --file "$pending/worker.jar" -C "$pending/classes" . -C "$base_dir/src/function" worker.py
# 新安装和复制后的运行时都要在最终路径加载扩展。仅运行固定样例，业务函数仍由沙箱限时执行。
OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 "$dest/bin/python3.12" -I -B - <<'PY'
import sys
import numpy as np
import pandas as pd

versions = (sys.version_info[:3], pd.__version__, np.__version__)
if versions != ((3, 12, 13), "2.2.3", "2.2.4"):
    raise SystemExit(f"函数运行时版本与服务声明不符，Python、pandas、NumPy 实际版本为 {versions}")
rows = pd.DataFrame({"eligible": [True, False, True], "amount": np.array([20, 10, 30], dtype=np.int64)})
total = rows.loc[rows["eligible"], "amount"].sum()
if total != 50:
    raise SystemExit("函数运行时校验失败，筛选求和结果与预期不符")
print(f"函数运行时校验通过，pandas {pd.__version__}、NumPy {np.__version__}，筛选求和结果为 {total}")
PY
mv "$pending/worker.jar" "$dest/worker.jar"

#!/bin/sh
# 黑盒验收专用。必须使用临时数据目录，生产启动器不会开启测试探针。
set -eu
: "${MODEL_UI_DATA_DIR:?需要隔离运行库}"
case "$MODEL_UI_DATA_DIR" in
  "$HOME/Library/Application Support/ModelUI"|"$HOME/Library/Application Support/ModelUI/") exit 64 ;;
esac
base_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
# 常规套件仅访问本次测试创建的替身。显式实网检查独立执行，不开验收探针。
if [ "${MODEL_UI_TEST_MANUAL_PROVIDER:-}" = "explicit-live" ] && [ -z "${CI:-}" ] && [ -z "${HELM_FIXTURES_ONLY:-}" ]; then
    unset MODEL_UI_ACCEPTANCE_PROBES MODEL_UI_TEST_DECISIONS
else
    export MODEL_UI_ACCEPTANCE_PROBES=1 MODEL_UI_TEST_LOCAL_MODELS_ONLY=1
fi
export MODEL_UI_FUNCTION_RUNTIME=${MODEL_UI_FUNCTION_RUNTIME:-"$base_dir/target/function-jep"}
java_bin="${MODEL_UI_JAVA:-$base_dir/target/java-toolchain/jdk/bin/java}"
if [ ! -x "$java_bin" ]; then java_bin="${JAVA_HOME:+$JAVA_HOME/bin/}java"; fi
# 同一份隔离数据库及其重启使用同一版本，避免重新构建截断 JVM 尚待加载的 JAR。
runtime_jar="$MODEL_UI_DATA_DIR/acceptance-service.jar"
if [ ! -f "$runtime_jar" ]; then
    snapshot=$(mktemp "$MODEL_UI_DATA_DIR/jar.XXXXXX")
    cp "$base_dir/target/model-ui-service.jar" "$snapshot"
    mv -f "$snapshot" "$runtime_jar"
fi
exec "$java_bin" -XX:ActiveProcessorCount=4 -Xms32m -Xmx256m -jar "$runtime_jar"

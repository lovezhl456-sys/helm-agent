#!/bin/sh
# 在项目根目录生成可执行 JAR 和与本机架构相符的 Java 运行镜像。
set -eu
base_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$base_dir"
if [ -z "${JAVA_HOME:-}" ]; then
    if [ -x target/java-toolchain/jdk/bin/java ]; then JAVA_HOME="$base_dir/target/java-toolchain/jdk"
    elif [ -x /usr/libexec/java_home ]; then JAVA_HOME=$(/usr/libexec/java_home)
    else JAVA_HOME=$(dirname "$(dirname "$(realpath "$(command -v javac)")")")
    fi
fi
export JAVA_HOME
if [ -x target/java-toolchain/maven/bin/mvn ]; then mvn_cmd="$base_dir/target/java-toolchain/maven/bin/mvn"; else mvn_cmd=mvn; fi
"$mvn_cmd" -B -ntp "-Dmaven.repo.local=$base_dir/target/maven-repository" package
if [ ! -x target/model-ui-jre/bin/java ] || ! cmp -s "$JAVA_HOME/release" target/model-ui-jre/source-jdk-release; then
    temp_dir=$(mktemp -d "$base_dir/target/jre.XXXXXX")
    "$JAVA_HOME/bin/jlink" --add-modules java.se,jdk.crypto.ec,jdk.unsupported,jdk.crypto.cryptoki,jdk.charsets,jdk.localedata,jdk.management,jdk.zipfs,jdk.jfr,jdk.naming.dns,jdk.net --strip-debug --no-man-pages --no-header-files --compress=2 --output "$temp_dir/runtime"
    cp "$JAVA_HOME/release" "$temp_dir/runtime/source-jdk-release"
    if [ -d target/model-ui-jre ]; then mv target/model-ui-jre "$temp_dir/previous-runtime"; fi
    mv "$temp_dir/runtime" target/model-ui-jre
fi

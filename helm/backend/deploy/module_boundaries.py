"""核对业务包的源码依赖和实际投产 JAR，保留 JDK 标准工具链。"""
import argparse
from collections import defaultdict
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile


BACKEND = Path(__file__).resolve().parents[1]
JAVA = BACKEND / "src/main/java/local/modelui"
PREFIX = "local.modelui"
BOOT = "BOOT-INF/classes/"

# 只限制明确的底层职责。其余模块可按需协作，但不能引入循环或依赖应用装配入口。
FOUNDATIONS = {
    "core": set(),
    "persistence": {"core"},
    "execution.trace": {"core"},
    "knowledge.definition": {"core"},
    "integration.http.definition": {"core", "persistence"},
    "resources.catalog": {"core", "persistence"},
    "resources.history": {"core", "persistence"},
    "quality.data": {"core", "persistence"},
}
IMPORT = re.compile(r"^import\s+(?:static\s+)?local\.modelui\.([\w.*]+)\s*;", re.MULTILINE)
PACKAGE = re.compile(r"^package\s+([\w.]+)\s*;", re.MULTILINE)
FIELD = re.compile(r"^\s*public\s+((?:static\s+|final\s+|volatile\s+)*)[\w.<>?, \[\]]+\s+\w+\s*[=;]", re.MULTILINE)


def source_graph(root):
    """源码检查也能识别编译后已内联的常量。导入嵌套类型时以顶层文件的包为准。"""
    by_class = {file.relative_to(root).with_suffix("").as_posix().replace("/", "."): file
                for file in root.rglob("*.java")}
    edges = set()
    exported = set()
    errors = []
    if "Application" not in by_class:
        errors.append("缺少应用入口 Application.java")
    for name, file in sorted(by_class.items()):
        package = name.rpartition(".")[0]
        text = file.read_text(encoding="utf-8")
        expected = PREFIX + ("." + package if package else "")
        if not package and name != "Application":
            errors.append(f"{name} 应移入对应业务包")
        if PACKAGE.findall(text) != [expected]:
            errors.append(f"{name} 包声明和目录不一致，应为 {expected}")
        if re.search(r"^public\s+", text, re.MULTILINE):
            exported.add(name)
        for match in FIELD.finditer(text):
            if "final" not in match[1].split():
                errors.append(f"{name} 不应公开可写字段")
        for target in IMPORT.findall(text):
            if "*" in target:
                errors.append(f"{name} 应明确导入的类型或成员 {target}")
                continue
            owner = target
            while owner and owner not in by_class:
                owner = owner.rpartition(".")[0]
            if not owner:
                errors.append(f"{name} 导入的业务类型不存在 {target}")
                continue
            dependency = owner.rpartition(".")[0]
            if dependency != package:
                edges.add((package, dependency))
    return set(by_class), edges, exported, errors


def graph_errors(edges):
    graph = defaultdict(set)
    for origin, target in sorted(edges):
        if not target:
            yield f"{origin} 不得反向依赖 Application"
        if origin in FOUNDATIONS and target not in FOUNDATIONS[origin]:
            yield f"{origin} 不得依赖 {target}"
        if origin == "execution" and target.split(".")[0] in {"agent", "quality", "web"}:
            yield f"执行器不得反向调用 {target}，请通过装配入口注入接口"
        graph[origin].add(target)

    visited, path = set(), []

    def visit(node):
        if node in path:
            yield "包依赖成环 " + " → ".join(path[path.index(node):] + [node])
        elif node not in visited:
            path.append(node)
            for dependency in sorted(graph.get(node, ())):
                yield from visit(dependency)
            path.pop()
            visited.add(node)

    for node in sorted(graph):
        yield from visit(node)


def binary_dependencies(output):
    # 按类核对真实调用者。跨包返回类型可由 var 推断，仅靠 import 会误判。
    edges, referenced = set(), set()
    pattern = r"^\s*local\.modelui\.([\w.$]+)\s+->\s+local\.modelui\.([\w.$]+)\s"
    for source, target in re.findall(pattern, output, re.MULTILINE):
        origin = source.rpartition(".")[0]
        destination = target.rpartition(".")[0]
        if origin != destination:
            edges.add((origin, destination))
            referenced.add(target.split("$")[0])
    if not edges:
        raise ValueError("jdeps 未识别业务包依赖")
    return edges, referenced


def compiled_graph(jar):
    """只提取 Helm 业务类。直接检查交付物，避免误读本机残留的 target/classes。"""
    java_home = os.getenv("JAVA_HOME")
    jdeps = Path(java_home) / "bin/jdeps" if java_home else "jdeps"
    with TemporaryDirectory(prefix="helm-packages-") as tmp, ZipFile(jar) as archive:
        compiled = set()
        for name in archive.namelist():
            if not re.fullmatch(BOOT + r"local/modelui/(?:\w+/)*[\w$]+\.class", name):
                continue
            archive.extract(name, tmp)
            relative = name.removeprefix(BOOT + "local/modelui/").removesuffix(".class")
            compiled.add(relative.replace("/", ".").split("$")[0])
        if not compiled:
            raise ValueError("找不到 Spring Boot 业务类")
        output = subprocess.check_output(
            [jdeps, "-verbose:class", "-filter:none", "--ignore-missing-deps", Path(tmp) / BOOT],
            text=True,
        )
    edges, referenced = binary_dependencies(output)
    return compiled, edges, referenced


def visibility_errors(exported, referenced):
    # Application 由启动器加载。其余顶层类型只有在其他包实际引用时才需要 public。
    for name in sorted(exported - referenced - {"Application"}):
        yield f"{name} 没有跨包引用，应收回为包内可见"


def class_errors(source, compiled):
    for name in sorted(source - compiled):
        yield f"服务包缺少 {name}"
    for name in sorted(compiled - source):
        yield f"服务包有过期或未知的类 {name}，请使用干净目录构建"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jar", type=Path, help="同时检查实际运行的服务包")
    args = parser.parse_args()
    classes, edges, exported, errors = source_graph(JAVA)
    if args.jar:
        compiled, binary_edges, referenced = compiled_graph(args.jar)
        errors.extend(visibility_errors(exported, referenced))
        errors.extend(class_errors(classes, compiled))
        edges.update(binary_edges)
    errors.extend(graph_errors(edges))
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"业务模块检查通过，{len(classes)} 个顶层类，{len(edges)} 条跨包依赖。")


if __name__ == "__main__":
    main()

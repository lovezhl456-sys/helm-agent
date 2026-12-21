"""Helm 提交门禁。测试只用独立临时库、应用包和回环替身。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT.parent
REPO = PROJECT.parent
JAR = ROOT / "target/model-ui-service.jar"
PYTHON = [sys.executable, "-B", "-u"]
JOBS = ("implementation", "quality", "mysql", "phase1", "versions", "product", "native")


def prepare():
    env = {k:v for k,v in os.environ.items() if not k.startswith(("MODEL_UI_", "COMPOSE_", "HELM_"))}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["HELM_FIXTURES_ONLY"] = "1"
    env["HELM_TEST_MYSQL_IMAGE"] = os.getenv("HELM_TEST_MYSQL_IMAGE","mysql:8.4")
    if not env.get("JAVA_HOME") and (ROOT/"target/java-toolchain/jdk/bin/java").is_file():
        env["JAVA_HOME"] = str(ROOT/"target/java-toolchain/jdk")
    if env.get("JAVA_HOME"):
        env["PATH"] = env["JAVA_HOME"] + "/bin" + os.pathsep + env["PATH"]
    # 所有测试都从 backend 通过 -m 运行，避免加载终端额外指定的同名模块。
    env.pop("PYTHONPATH", None)
    return env


def test_module(module, *args):
    """在 backend 目录执行仓内模块，避免将每个用例目录加入包搜索路径。"""
    return [*PYTHON, "-m", "tests." + module, *args]


def tasks(job):
    if job == "implementation":
        yield test_module("suites.contracts.ci_inputs_test")
        yield [*PYTHON, "../deploy/toolcall-source.py"]
        yield test_module("suites.contracts.fixture_isolation")
        yield test_module("suites.integrations.model_settings")
        yield test_module("suites.integrations.tool_call_compat")
        yield test_module("suites.integrations.tool_execution")
        yield test_module("suites.knowledge.knowledge_sheet_import")
        yield test_module("suites.contracts.verify_cli_test")
        yield test_module("suites.contracts.verify_cli_test", "--probe", "quick")
        yield test_module("suites.execution.runtime_acceptance", "deploy/java-test-service.sh", "proxy")
        yield ["sh", "deploy/check.sh", "--implementation"]
        yield test_module("suites.execution.run_capacity")
        yield test_module("suites.team.team_matrix")
    elif job == "quality":
        yield test_module("quality_acceptance", "--suite", "portable", "--report", "target/ci-quality.json")
    elif job == "mysql":
        yield test_module("suites.mysql.mysql_contracts")
        flags = ["--portable"] if platform.system() == "Linux" else []
        yield test_module("suites.mysql.mysql_quality", *flags)
        yield test_module("suites.team.team_matrix", "--mysql")
        yield test_module("suites.execution.run_capacity", "--mysql")
        yield test_module("suites.integrations.tool_execution", "--mysql")
        yield test_module("suites.knowledge.knowledge_sheet_import", "--mysql")
    elif job == "phase1":
        yield ["node", "tests/browser/support/browser_fixture_scope_test.cjs"]
        yield test_module("suites.knowledge.knowledge_acceptance")
        for name, flags in [
            ("conversation", []), ("conversation_ui", []), ("quality", ["--browser"]),
            ("draft", ["--browser"]), ("draft_coverage", []), ("draft_order", []), ("operations", []),
            ("waiting", ["--browser"]), ("retention_events", []), ("retention_reviews", []),
            ("promotion_chain", []), ("resources", ["--desktop"]),
        ]:
            yield test_module("suites.operations.phase1_" + name, "--mysql", *flags)
        yield test_module("suites.operations.phase1_trace")
        yield test_module("suites.quality.quality_aftercare_matrix", "--mysql")
    elif job == "versions":
        for suite in ("versions", "lifecycle", "desktop"):
            yield test_module("suites.versions.phase2_" + suite, "--mysql")
    elif job == "product":
        yield test_module("suites.integrations.model_settings", "--browser")
        yield test_module("suites.desktop.product_directory")
        yield test_module("suites.desktop.product_canvas")
        yield test_module("suites.agents.agent_editor_recovery", "--mysql")
        yield test_module("suites.desktop.product_actions", "--mysql")
        yield test_module("suites.desktop.product_canvas_continuity")
        yield test_module("suites.desktop.product_desktop")
        yield test_module("suites.desktop.product_forms")
        yield test_module("suites.desktop.product_governance", "--mysql", "--browser")
    elif job == "native":
        yield test_module("suites.integrations.functions_acceptance", "deploy/java-test-service.sh")
        yield test_module("suites.operations.phase1_resources", "--only", "jep")
        yield test_module("quality_acceptance", "--suite", "us4", "--report", "target/ci-us4.json")


def build(env):
    maven = ROOT/"target/java-toolchain/maven/bin/mvn"
    cmd = [str(maven), "-Dmaven.repo.local="+str(ROOT/"target/maven-repository")] if maven.is_file() else ["mvn"]
    subprocess.run([*cmd,"-B","-ntp","package"], cwd=ROOT, env=env, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job", choices=(*JOBS,"all"),default="all")
    parser.add_argument("--built",action="store_true",help="复用本次检出刚构建的同一服务包")
    parser.add_argument("--tracked",action="store_true",help="干净检出校验受 Git 管控的输入")
    args = parser.parse_args()
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        parser.error("验收须启用断言")
    env = prepare()
    jobs = JOBS if args.job=="all" else [args.job]
    if "native" in jobs and platform.system() != "Darwin":
        parser.error("native 需要 macOS Jep 沙箱，Linux 请分别运行其余作业，并在 macOS 运行 native")
    subprocess.run(PYTHON + [str(PROJECT/"deploy/check-layout.py")] +
                   (["--require-tracked"] if args.tracked else []),cwd=REPO,env=env,check=True)
    paths = ["--","helm",".github/workflows/helm-ci.yml",".gitignore",".dockerignore","AGENTS.md","README.md","SECURITY.md"]
    diffs = [[], ["--cached"]]
    if args.tracked and subprocess.run(["git","rev-parse","-q","--verify","HEAD^"],cwd=REPO,
                                       stdout=subprocess.DEVNULL,env=env).returncode==0:
        diffs.append(["HEAD^","HEAD"])
    for refs in diffs:
        subprocess.run(["git","diff","--check",*refs,*paths],cwd=REPO,env=env,check=True)
    subprocess.run(PYTHON + ["deploy/ci_inputs.py"],cwd=ROOT,env=env,check=True)
    if args.tracked:
        subprocess.run(["git","ls-files","--error-unmatch",".github/workflows/helm-ci.yml",
                        "helm/backend/deploy/ci.py"],cwd=REPO,env=env,check=True)
    if not args.built:
        build(env)
    fingerprint = hashlib.sha256(JAR.read_bytes()).hexdigest()
    commit = subprocess.check_output(["git","rev-parse","HEAD"],cwd=REPO,text=True,env=env).strip()
    inputs = subprocess.check_output(["git","ls-files","--stage","-z",*paths],cwd=REPO,env=env)
    metadata = dict(commit=commit, indexSha256=hashlib.sha256(inputs).hexdigest(),
                    platform=platform.system(),architecture=platform.machine(),python=platform.python_version())
    if any(job in jobs for job in ("mysql","phase1","versions","product")):
        metadata["mysqlImage"] = subprocess.check_output(["docker","image","inspect","--format","{{.Id}}",
            env["HELM_TEST_MYSQL_IMAGE"]],cwd=ROOT,env=env,text=True).strip()
    print("本次验收 JAR SHA-256",fingerprint,flush=True)
    env.update(MODEL_UI_QUALITY_JAR=str(JAR),HELM_CHECK_BUILT="1")
    results=[]
    report=ROOT/f"target/ci-{args.job}-result.json"
    for job in jobs:
        for cmd in tasks(job):
            name=" ".join(cmd[3:] if cmd[:3]==PYTHON else cmd)
            print("开始",job,name,flush=True)
            if hashlib.sha256(JAR.read_bytes()).hexdigest()!=fingerprint:
                raise RuntimeError("测试期间运行包发生变化，停止混用不同制品。")
            start=time.monotonic()
            process=subprocess.run(cmd,cwd=ROOT,env=env)
            results.append(dict(job=job,test=name,passed=process.returncode==0,seconds=round(time.monotonic()-start,2)))
            report.write_text(json.dumps(dict(**metadata,sha256=fingerprint,checks=results),indent=2,ensure_ascii=False)+"\n")
            if process.returncode:
                print("失败",job,name,file=sys.stderr,flush=True)
    if hashlib.sha256(JAR.read_bytes()).hexdigest()!=fingerprint:
        raise RuntimeError("运行包发生变化。")
    print("完成",sum(r["passed"] for r in results),"/",len(results),report.name)
    return int(not results or not all(r["passed"] for r in results))


if __name__=="__main__":
    sys.exit(main())

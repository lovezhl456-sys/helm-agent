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
    env["PYTHONPATH"] = str(ROOT/"tests")
    return env


def tasks(job):
    if job == "implementation":
        yield PYTHON + ["tests/ci_inputs_test.py"]
        yield PYTHON + ["../deploy/toolcall-source.py"]
        yield PYTHON + ["tests/fixture_isolation.py"]
        yield PYTHON + ["tests/model_settings.py"]
        yield PYTHON + ["tests/tool_call_compat.py"]
        yield PYTHON + ["tests/tool_execution.py"]
        yield PYTHON + ["tests/verify_cli_test.py"]
        yield PYTHON + ["tests/verify_cli_test.py","--probe","quick"]
        yield PYTHON + ["tests/runtime_acceptance.py","deploy/java-test-service.sh","proxy"]
        yield ["sh", "deploy/check.sh", "--implementation"]
        yield PYTHON + ["tests/run_capacity.py"]
        yield PYTHON + ["tests/team_matrix.py"]
    if job == "quality":
        yield PYTHON + ["tests/quality_acceptance.py", "--suite", "portable", "--report", "target/ci-quality.json"]
    if job == "mysql":
        for name in ("mysql_contracts", "mysql_quality", "team_matrix", "run_capacity", "tool_execution"):
            flags = [] if name.startswith("mysql_") else ["--mysql"]
            if name == "mysql_quality" and platform.system() == "Linux":
                flags = ["--portable"]
            yield PYTHON + [f"tests/{name}.py", *flags]
    if job == "phase1":
        yield ["node","tests/browser_fixture_scope_test.cjs"]
        for name, flags in [
            ("conversation", []), ("conversation_ui", []), ("quality", ["--browser"]),
            ("draft", ["--browser"]), ("draft_coverage", []), ("draft_order", []), ("operations", []),
            ("waiting", ["--browser"]),
            ("retention_events", []), ("retention_reviews", []), ("promotion_chain", []),
            ("resources", ["--desktop"])
        ]:
            yield PYTHON + [f"tests/phase1_{name}.py", "--mysql", *flags]
        yield PYTHON + ["tests/phase1_trace.py"]
        yield PYTHON + ["tests/quality_aftercare_matrix.py", "--mysql"]
    if job == "versions":
        for suite in ("versions","lifecycle","desktop"):
            yield PYTHON + [f"tests/phase2_{suite}.py","--mysql"]
    if job == "product":
        yield PYTHON + ["tests/model_settings.py", "--browser"]
        yield PYTHON + ["tests/product_directory.py"]
        yield PYTHON + ["tests/product_canvas.py"]
        yield PYTHON + ["tests/agent_editor_recovery.py", "--mysql"]
        yield PYTHON + ["tests/product_actions.py", "--mysql"]
        yield PYTHON + ["tests/product_canvas_continuity.py"]
        yield PYTHON + ["tests/product_desktop.py"]
        yield PYTHON + ["tests/product_forms.py"]
        yield PYTHON + ["tests/product_governance.py", "--mysql", "--browser"]
    if job == "native":
        yield PYTHON + ["tests/functions_acceptance.py", "deploy/java-test-service.sh"]
        yield PYTHON + ["tests/phase1_resources.py", "--only", "jep"]
        yield PYTHON + ["tests/quality_acceptance.py", "--suite", "us4", "--report", "target/ci-us4.json"]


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
    paths = ["--","helm",".github/workflows/helm-ci.yml",".gitignore",".dockerignore","README.md"]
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

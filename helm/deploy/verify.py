"""Helm 日常离线验收。quick 为固定样本，full 复用 CI 套件，failed 只重跑已有失败。"""
import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import platform
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import time

BACKEND = Path(__file__).resolve().parents[1] / "backend"


def load_ci():
    # verify.py 和 ci.py 也支持单独从命令行执行，固定读取当前检出的作业定义。
    spec = spec_from_file_location("helm_backend_ci", BACKEND / "deploy/ci.py")
    if spec is None or spec.loader is None:
        raise ImportError("找不到 Helm 后端 CI 定义")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ci = load_ci()

REPORT = BACKEND / "target/verify"
CASES = {
    "R01": "审批预览与实际派发一致", "R02": "API 结果不覆盖会话变量",
    "R03": "请求和业务指标的分母与方向", "R04": "冲突评分阻止放量",
    "R05": "无效证据不触发自动停流", "R06": "会话乱序、重试和重启",
    "R07": "失效依赖阻止登记稳定版", "R08": "完整草稿候选与回归覆盖",
    "R09": "精确型号、同名消歧与标签", "R10": "资源验证失败和恢复",
    "R11": "跨 Agent 队列与公平调度", "R12": "请求、业务回执和复核原文到期",
    "R13": "业务样本来源和旧审批失效", "R14": "建库并发和幂等重试",
    "R15": "试检和工作流的字节上限", "R16": "长切片语义检索与旧索引",
    "R17": "执行日志返回后焦点恢复",
}
LABEL = {"passed": "通过", "failed": "失败", "missing": "缺依赖", "unsupported": "平台不适用", "pending": "未执行"}
EXTRAS = {"mysql": "本机 Docker 与已缓存的 MySQL 8.4", "browser": "Node.js、Playwright 与 Chromium",
          "bge": "本机 BGE 运行时", "native": "macOS Jep 沙箱", "node": "Node.js", "openssl": "OpenSSL",
          "git": "Git"}
PY = tuple(ci.PYTHON)


def script_path(command):
    """保留检查 ID 和仓内源码路径。执行方式可以是模块、脚本或 Node 命令。"""
    if command[:len(PY)] != PY:
        return command[1]
    args = command[len(PY):]
    if args[0] == "-m":
        return args[1].replace(".", "/") + ".py"
    return args[0]


def module_command(name, *args):
    return tuple(ci.test_module(name, *args))


@dataclass(frozen=True)
class Check:
    key: str
    title: str
    cases: tuple
    command: tuple
    needs: tuple = ()

    @property
    def source(self):
        return script_path(self.command)


def catalog():
    # 只使用这里声明的参数和仓库现有 CI 任务。报告与命令行不能传入脚本、地址或任意命令。
    cli = "suites.contracts.verify_cli_test"
    ops = "suites.operations.phase1_"
    yield Check("quick", "审批、变量、指标、冲突评分与深检证据", ("R01", "R02", "R03", "R04", "R05"),
                module_command(cli, "--probe", "quick"))
    for case, task in {
        "R01": (ops + "conversation", "approvals"),
        "R02": (ops + "conversation", "aliases"),
        "R03": (ops + "quality", "metrics"),
        "R04": (ops + "quality", "scores"),
        "R05": (ops + "quality", "proof"),
        "R06": (ops + "conversation", "turns"),
        "R07": (cli, "--probe", "dependencies"),
        "R08": (cli, "--probe", "draft"),
        "R09": (cli, "--probe", "identifiers"),
        "R10": (ops + "resources", "--only", "evidence"),
        "R11": (cli, "--probe", "queues"),
        "R12": (cli, "--probe", "retention"),
        "R13": (ops + "quality", "scope", "knowledge"),
        "R14": (ops + "resources", "--only", "retry"),
        "R15": (cli, "--probe", "bytes"),
        "R16": (cli, "--probe", "semantic"),
        "R17": (ops + "trace",),
    }.items():
        extra = {"R16": ("bge",), "R17": ("browser",)}.get(case, ())
        yield Check(case, CASES[case], (case,), module_command(*task), extra)
    for case, name in (("R08", "draft_coverage"), ("R08", "draft_order"), ("R11", "waiting"), ("R12", "retention_events"),
                       ("R12", "retention_reviews"), ("R13", "promotion_chain")):
        yield Check(case+"-"+name, CASES[case], (case,), module_command(ops + name))
    links = {
        "conversation": "R01 R02 R06", "conversation_ui": "R01 R02", "quality": "R03 R04 R05 R13",
        "draft": "R07 R08", "draft_order": "R01 R08", "draft_coverage": "R08", "operations": "R11 R12", "waiting": "R11",
        "retention_events": "R12", "retention_reviews": "R12", "promotion_chain": "R08 R13",
        "resources": "R09 R10 R14 R15 R16", "trace": "R17",
    }
    for job in ci.JOBS:
        for raw in ci.tasks(job):
            cmd = tuple(raw)
            script = script_path(cmd)
            name = Path(script).stem
            needs = []
            if "--mysql" in cmd or job == "mysql":
                needs.append("mysql")
            if job == "native" or (name == "mysql_quality" and "--portable" not in cmd):
                needs.append("native")
            if job == "product" or name in ("phase1_trace", "phase1_conversation_ui", "phase2_desktop", "browser_fixture_scope_test") or "--browser" in cmd or "--desktop" in cmd:
                needs.append("browser")
            if name == "runtime_acceptance" and "proxy" in cmd:
                needs.append("openssl")
            if name in ("phase1_resources", "knowledge_acceptance") and job != "native":
                needs.append("bge")
            if name == "check":
                needs.extend(("node", "openssl"))
            if name in ("ci_inputs_test", "verify_cli_test"):
                needs.append("git")
            if name == "quality_acceptance":
                # 分开运行各组，缺浏览器不会挡住其余后端检查。避免 CI 原始明细落在验收报告目录。
                quality = runpy.run_path(str(BACKEND / script))
                suite = cmd[cmd.index("--suite")+1]
                for section in quality["groups"].get(suite, [suite]):
                    extra = ("browser",) if section in [*quality["browser"], "desktop"] else ()
                    if section == "review_runtime":
                        extra = ("node",)
                    yield Check(f"ci.{job}.{section}", f"{job} / {section}", (),
                                module_command("quality_acceptance", "--suite", section), tuple(needs)+extra)
                continue
            cases = tuple(links.get(name.removeprefix("phase1_"), "").split())
            if job == "native" and name == "phase1_resources":
                cases = ("R10",)
            if "--probe" in cmd:
                name += "."+cmd[cmd.index("--probe")+1]
            yield Check(f"ci.{job}.{name}", f"{job} / {name}", cases, cmd, tuple(needs))
            if name == "mysql_quality" and "--portable" in cmd:
                yield Check("ci.mysql.repair", "MySQL / Jep 联合修复", (),
                            module_command("suites.mysql.mysql_quality", "repair"), ("native", "mysql"))


def selection(mode, cases, registry):
    if mode == "quick":
        return [v for v in registry.values() if v.key.startswith("R") and cases.intersection(v.cases)] if cases else [registry["quick"]]
    return [v for v in registry.values() if v.key.startswith("ci.") and (not cases or cases.intersection(v.cases))]


def previous(registry):
    path = REPORT / "latest.json"
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1_000_000:
        raise ValueError
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("checks"), list):
        raise ValueError
    statuses = {}
    for item in data["checks"]:
        if not isinstance(item, dict):
            raise ValueError
        key, status = item.get("id"), item.get("status")
        if not isinstance(key, str) or key not in registry or key in statuses or not isinstance(status, str) or status not in LABEL:
            raise ValueError
        statuses[key] = status
    if not statuses:
        raise ValueError
    return statuses


def env_for_tests():
    # 避免沿用外部服务、模型配置、认证令牌、代理以及生产 Compose 项目。
    allowed = ("HOME", "PATH", "LANG", "LC_ALL", "JAVA_HOME", "PYTHONDONTWRITEBYTECODE",
               "TMPDIR", "TEMP", "TMP", "NODE_PATH", "PLAYWRIGHT_BROWSERS_PATH", "CHROME", "HELM_TEST_MYSQL_IMAGE")
    env = {k: v for k, v in ci.prepare().items() if k in allowed}
    # 浏览器依赖可在当前检出预置一次，不扫描全机 npm 缓存，也不自动下载。
    tools = BACKEND / "target/test-tools"
    if (tools/"node_modules/playwright/package.json").is_file():
        env.setdefault("NODE_PATH",str(tools/"node_modules"))
    if (tools/"chromium").is_file() and os.access(tools/"chromium",os.X_OK):
        env.setdefault("CHROME",str((tools/"chromium").resolve()))
    env.update(MODEL_UI_QUALITY_JAR=str(ci.JAR), HELM_CHECK_BUILT="1", HELM_FIXTURES_ONLY="1")
    return env


def capture(args, env, timeout=15):
    try:
        run = subprocess.run(args, cwd=BACKEND, env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, timeout=timeout, check=False)
        return run.stdout.decode(errors="replace") if run.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def available(key, env):
    if key == "mysql":
        image = env["HELM_TEST_MYSQL_IMAGE"]
        if not re.fullmatch(r"[\w./:-]*mysql:8\.4", image) or image.startswith("-"):
            return False
        host = capture(["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"], env).strip()
        if not host.startswith("unix://"):
            return False
        candidates=[image]
        if "HELM_TEST_MYSQL_IMAGE" not in os.environ and image=="mysql:8.4":
            candidates.append("mirror.gcr.io/library/mysql:8.4")
        for name in candidates:
            if capture(["docker","image","inspect","--format","{{.Id}}",name],env).strip().startswith("sha256:"):
                env["HELM_TEST_MYSQL_IMAGE"]=name
                return True
        return False
    if key == "native":
        root = BACKEND / "target/function-jep"
        return (root/"worker.jar").is_file() and (root/"lib/python3.12/site-packages/jep/libjep.jnilib").is_file()
    if key == "bge":
        root = BACKEND / "target/knowledge-runtime"
        return all((root/f).is_file() for f in ("model/model.onnx", "model/tokenizer.json", "python/bin/python"))
    if key == "browser":
        test = """const {chromium}=require('playwright'),fs=require('fs');
        if(fs.existsSync(process.env.CHROME||chromium.executablePath())) console.log('ready');"""
        return capture(["node", "-e", test], env).strip() == "ready"
    return bool(shutil.which(key, path=env.get("PATH")))


def build(env, built):
    if not built:
        local = BACKEND / "target/java-toolchain/maven/bin/mvn"
        args = [str(local), "-Dmaven.repo.local="+str(BACKEND/"target/maven-repository")] if local.is_file() else ["mvn"]
        result = subprocess.run([*args, "-o", "-B", "-ntp", "package"], cwd=BACKEND, env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        if result.returncode:
            raise ValueError
    if not ci.JAR.is_file() or ci.JAR.is_symlink():
        raise ValueError
    return fingerprint()


def fingerprint():
    return hashlib.sha256(ci.JAR.read_bytes()).hexdigest()


def aftercare_note(output):
    # 只允许合成订单统计数字进入报告，不能透传服务端原文或脚本打印的任意文字。
    try:
        row = json.loads(output.splitlines()[-1])
        fields = ("orders", "turnRetries", "orderReads", "fixtureModelCalls", "matchedModelReceipts", "realModelCalls")
        if row["channel"] != "fixture" or any(type(row[k]) is not int or not 0 <= row[k] < 100000 for k in fields):
            raise ValueError
        if (not row["orders"] or row["orderReads"] != row["orders"] or row["realModelCalls"] or
                not row["fixtureModelCalls"] or row["fixtureModelCalls"] != row["matchedModelReceipts"]):
            raise ValueError
    except (ValueError, IndexError, KeyError, TypeError, RecursionError):
        return "failed", "售后场景的查单或本地模型回执数量无法核实"
    return "passed", ("{orders} 笔订单，重试 {turnRetries} 次，查单 {orderReads} 次。"
                      "本地替身 {fixtureModelCalls} 次，回执匹配 {matchedModelReceipts} 次，真实大模型 0 次").format(**row)


def run(check, env):
    try:
        result = subprocess.run(check.command, cwd=BACKEND, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, check=False)
    except OSError:
        return "failed", "启动检查进程失败"
    if result.returncode == 0 and check.key == "ci.phase1.quality_aftercare_matrix":
        return aftercare_note(result.stdout)
    if result.returncode == 0:
        return "passed", ""
    # 只解析仓内测试文件和行号，不回显异常、数据、日志或服务器响应。
    frames = re.findall(rb'File "[^"\n]*/(tests/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+\.py)", line (\d{1,6})', result.stdout)
    location = ""
    for path, number in reversed(frames):
        if (BACKEND / path.decode()).is_file():
            location = "，"+path.decode()+" 第 "+number.decode()+" 行"
            break
    # 桌面断言在 Node 里执行，单报 Python 的 subprocess.run 行号无法定位操作。
    # 只保留真实存在的仓内脚本和行号，绝不带出请求参数、绝对路径或报错原文。
    script_frames = re.findall(rb"(?m)^[ \t]+at [^\r\n]*?/(tests/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+\.cjs):(\d{1,6}):\d{1,6}\)?[ \t]*\r?$", result.stdout)
    for path, number in script_frames:
        if (BACKEND / path.decode()).is_file():
            location = "，"+path.decode()+" 第 "+number.decode()+" 行"+location
            break
    return "failed", f"退出码 {result.returncode}"+location


def save(report, final=True):
    directory = REPORT
    directory.mkdir(parents=True, exist_ok=True)
    env = report["environment"]
    totals = {name: sum(r["status"] == key for r in report["checks"]) for key, name in LABEL.items()}
    summary = "，".join(f"{v} 项{k}" for k, v in totals.items() if v)
    lines = ["# Helm 验收", "", f"{report['startedAt']} · {report['mode']} · {summary}",
             "", "本地合成数据和回环模型替身。未覆盖的项目单列。", "",
             f"环境为 {env['os']} {env['architecture']}，Python {env['python']}，Java {env['java']}。",
             "", "Git 提交 \u0060"+env["commit"]+"\u0060", "",
             "运行包 SHA-256 \u0060"+(report["jarSha256"] or "未构建")+"\u0060", "",
             "| 检查 | 问题 | 状态 | 秒 | 入口 | 说明 |", "|---|---|---|---:|---|---|"]
    for item in report["checks"]:
        lines.append("| {id} · {title} | {cases} | {status} | {seconds} | {source} | {note} |".format(
            **{**item, "cases": " ".join(item["cases"]) or "基础回归", "status": LABEL[item["status"]]}))
    for ext, body in [("md", "\n".join(lines)+"\n"),
                      ("json", json.dumps(report, ensure_ascii=False, indent=2)+"\n")]:
        with tempfile.NamedTemporaryFile(mode="w", dir=directory, encoding="utf-8", delete=False) as f:
            f.write(body)
        os.replace(f.name, directory/("latest."+ext))
    if final:
        for item in report["checks"]:
            if item["status"] in ("unsupported", "missing", "pending"):
                print(item["id"], LABEL[item["status"]], item["note"])
        print(summary, "· helm/backend/target/verify/latest.md 和 latest.json")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("mode", choices=["quick", "full", "failed", "list"])
    focus = p.add_mutually_exclusive_group()
    focus.add_argument("--case", dest="cases", type=str.upper, action="append", choices=CASES,
                       help="按问题编号查找或运行，可连续指定多个编号")
    focus.add_argument("--job", choices=ci.JOBS, help="按 CI 作业查找、运行或重试")
    focus.add_argument("--check", dest="checks", action="append", metavar="ID",
                       help="按 list --job 给出的检查 ID 运行，可连续指定多个 ID")
    p.add_argument("--built", action="store_true", help="跳过构建，直接复用当前 target/model-ui-service.jar")
    args = p.parse_args(argv)
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        p.error("请启用 Python 断言")
    registry = {}
    for check in catalog():
        if check.key in registry:
            p.error("检查编号重复，请核对 CI 任务")
        registry[check.key] = check
    cases = set(args.cases or [])
    keys = set(args.checks or [])
    if args.mode == "quick" and (args.job or keys):
        p.error("快速检查按 --case 选择。单个作业或检查请使用 full --job 或 full --check")
    if any(k not in registry or not k.startswith("ci.") for k in keys):
        p.error("未知检查 ID。请先用 list --job 查看已登记的检查")
    def match(check):
        if args.job:
            return check.key.startswith("ci."+args.job+".")
        if keys:
            return check.key in keys
        return not cases or bool(cases.intersection(check.cases))
    if args.mode == "list":
        if args.job or keys:
            for check in registry.values():
                if match(check):
                    deps = "、".join(EXTRAS[n] for n in check.needs)
                    print(check.key, "·", check.source, "·", deps or "Java + SQLite")
            return 0
        for case, title in CASES.items():
            if not cases or case in cases:
                extra = "、".join(EXTRAS[n] for n in registry[case].needs)
                print(case, title, "·", registry[case].source, "·", extra or "Java + SQLite")
        return 0
    if REPORT.is_symlink() or REPORT.parent.is_symlink():
        p.error("报告目录必须位于本机项目的 target 中")
    pending = []
    if args.mode == "failed":
        try:
            statuses = previous(registry)
        except (OSError, ValueError, RecursionError):
            p.error("上次验收报告缺失或不符合当前检查清单，请先运行 quick 或 full")
        tasks = [registry[k] for k, v in statuses.items() if v == "failed" and match(registry[k])]
        pending = [(registry[k], v) for k, v in statuses.items() if v != "passed" and registry[k] not in tasks]
        if not tasks:
            print("没有匹配的失败检查。上次未通过或未执行的项目", len(pending))
            return 2 if pending else 0
    else:
        tasks = [c for c in selection(args.mode, cases, registry) if match(c)]
    if not tasks:
        p.error("没有匹配的检查")
    env = env_for_tests()
    java = re.search(r'version "([0-9][0-9._+-]{0,35})"', capture(["java", "-version"], env))
    commit = capture(["git", "rev-parse", "HEAD"], env).strip()
    details = dict(os=platform.system(), architecture=platform.machine(), python=platform.python_version(),
                   java=java[1] if java else "不可用", commit=commit if re.fullmatch("[a-f0-9]{40,64}", commit) else "未知")
    report = dict(version=1, mode=args.mode, startedAt=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  environment=details, jarSha256=None, checks=[])
    rows = report["checks"]
    deps = {}
    for check, old in [(c, None) for c in tasks]+pending:
        row = dict(id=check.key, title=check.title, cases=check.cases, source=check.source,
                   status=old or "pending", note="上次未完成，本轮未重跑" if old else "", seconds=0)
        rows.append(row)
        if old:
            continue
        if "native" in check.needs and platform.system() != "Darwin":
            row.update(status="unsupported", note="需要 macOS Jep 作业")
            continue
        missing = []
        for dep in check.needs:
            if dep not in deps:
                deps[dep] = available(dep, env)
            if not deps[dep]:
                missing.append(EXTRAS[dep])
        if missing:
            row.update(status="missing", note="、".join(missing))
    runnable = [(c, row) for c, row in zip(tasks, rows) if row["status"] == "pending"]
    if runnable:
        try:
            if not java:
                raise ValueError
            report["jarSha256"] = build(env, args.built)
        except (OSError, ValueError):
            for _, row in runnable:
                row.update(status="missing", note="检查 Java 与已有服务包" if args.built else "检查 Java、Maven 和离线依赖缓存")
            runnable = []
    save(report, final=False)
    for index, (check, row) in enumerate(runnable, 1):
        print(f"正在检查 [{index}/{len(runnable)}]", check.key, check.title, flush=True)
        started = time.monotonic()
        try:
            if fingerprint() != report["jarSha256"]:
                raise OSError
            status, note = run(check, env)
            if fingerprint() != report["jarSha256"]:
                raise OSError
            row.update(status=status, note=note, seconds=round(time.monotonic()-started, 2))
        except OSError:
            row.update(status="failed", note="运行包缺失或已变更，剩余项目未执行")
            break
        except KeyboardInterrupt:
            row.update(note="运行已中断")
            break
        print(LABEL[row["status"]], str(row["seconds"])+" 秒", row["note"], flush=True)
        save(report, final=False)
    save(report)
    return 1 if any(r["status"] == "failed" for r in rows) else 2 if any(r["status"] != "passed" for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())

"""独立选择验收套件，失败时保留异常并继续其余独立套件。"""
import argparse
import importlib
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import sys
import time
import traceback


evidence = ["stage_safety", "outcome_evidence", "tool_evidence", "knowledge_evidence"]
names = [
    "foundation", *(f"us{i}" for i in range(1, 9)), "chain", "faults", "load",
    "partner_contract", "provider_evidence", "responses", "responses_replay", "missing_input",
    *evidence,
]
review = ["review_control", "review_integrity", "review_runtime", "review_knowledge"]
browser = ["review_desktop", "review_control_ui"]
groups = {
    "all": names + review,
    "review": review + browser,
    "full": names + review + browser + ["desktop"],
    "evidence": evidence,
}
# Linux 宿主没有容器中的 Jep 进程。us4 由独立 macOS 作业执行，不能降级到无隔离 Python。
groups["portable"] = [case for case in groups["full"] if case != "us4"]

# 保留命令行的验收编号，脚本名称按实际业务职责组织。
MODULES = {
    "foundation": "tests.suites.quality.quality_foundation",
    "us1": "tests.suites.quality.requests",
    "us2": "tests.suites.quality.inspection",
    "us3": "tests.suites.quality.outcomes",
    "us4": "tests.suites.quality.repairs",
    "us5": "tests.suites.quality.replay",
    "us6": "tests.suites.quality.admission",
    "us7": "tests.suites.quality.experiments",
    "us8": "tests.suites.quality.metrics",
    "chain": "tests.suites.quality.quality_chain",
    "faults": "tests.suites.quality.quality_faults",
    "load": "tests.suites.quality.quality_load",
    "partner_contract": "tests.suites.quality.quality_partner_contract",
    "provider_evidence": "tests.suites.quality.provenance.quality_provider_evidence",
    "responses": "tests.suites.quality.provenance.quality_responses",
    "responses_replay": "tests.suites.quality.provenance.quality_responses_replay",
    "missing_input": "tests.suites.quality.quality_missing_input",
    "stage_safety": "tests.suites.quality.provenance.quality_stage_safety",
    "outcome_evidence": "tests.suites.quality.provenance.quality_outcome_evidence",
    "tool_evidence": "tests.suites.quality.provenance.quality_tool_evidence",
    "knowledge_evidence": "tests.suites.quality.provenance.quality_knowledge_evidence",
    "review_control": "tests.suites.quality.review.quality_review_control",
    "review_integrity": "tests.suites.quality.review.quality_review_integrity",
    "review_runtime": "tests.suites.quality.review.quality_review_runtime",
    "review_knowledge": "tests.suites.quality.review.quality_review_knowledge",
    "review_desktop": "tests.suites.quality.review.quality_review_desktop",
    "review_control_ui": "tests.suites.quality.review.quality_review_control_ui",
    "desktop": "tests.suites.quality.quality_desktop",
}


def execute(suite, report):
    results = {}
    for name in groups.get(suite, [suite]):
        start = time.monotonic()
        try:
            details = importlib.import_module(MODULES[name]).run()
            results[name] = {"passed": True, "seconds": round(time.monotonic() - start, 2), "details": details}
        except Exception as error:
            results[name] = {"passed": False, "failure": type(error).__name__}
            traceback.print_exc()
        print(json.dumps({name: results[name]}, ensure_ascii=False, default=str), flush=True)
        if report:
            report.write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    return int(any(not result["passed"] for result in results.values()))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--suite", choices=[*groups["full"], *groups], default="all")
    parser.add_argument("--report", type=Path, help="保存不含模型密钥或业务正文的逐项结果")
    parser.add_argument("--baseline", type=Path, help="用于迁移和同负载对比的旧版运行包")
    args = parser.parse_args()
    if not __debug__:
        parser.error("验收须启用 Python 断言")
    if args.baseline:
        if not args.baseline.is_file():
            parser.error("找不到旧版运行包")
        os.environ["MODEL_UI_QUALITY_BASELINE"] = str(args.baseline.resolve())
    if __package__:
        return execute(args.suite, args.report)

    # 兼容原有的按文件运行方式。只在当前命令中绑定本仓库的 tests 包，
    # 不依赖调用者所在目录，也不让同名第三方包影响用例发现。
    from unittest.mock import patch
    spec = spec_from_file_location("tests", Path(__file__).with_name("__init__.py"))
    package = module_from_spec(spec)
    with patch.dict(sys.modules, {"tests": package}):
        spec.loader.exec_module(package)
        return execute(args.suite, args.report)


if __name__ == "__main__":
    sys.exit(main())

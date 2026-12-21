"""测试模块依赖与命令清单。仅检查本地源码，既不启动应用也不读取业务数据。"""
import ast
from graphlib import CycleError, TopologicalSorter
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


HELM = Path(__file__).resolve().parents[2]
BACKEND = HELM / "backend"
TESTS = BACKEND / "tests"

# 只允许组合已有业务断言。按上游验收任务和入口函数列出，不能用整包豁免借用数据准备函数。
COMPOSITIONS = {
    "agents.agent_canvas_routes": "agent_tool_policy.run",
    "contracts.fixture_isolation": "quality_provider_evidence.live",
    "contracts.verify_cli_test": """
        phase1_draft.dependencies phase1_draft.draft phase1_operations.queues
        phase1_operations.fair phase1_operations.retention phase1_resources.identifiers
        phase1_resources.byte_cases phase1_resources.semantic""",
    "desktop.browser_execution_journey": "execution_journeys.journey execution_journeys.degraded",
    "desktop.study_fixture": "execution_journeys.journey",
    "execution.runtime_acceptance": "authoring_acceptance.exercise workspace_acceptance.exercise proxy_routes.routes",
    "integrations.model_settings": "desktop.run",
    "integrations.tool_call_compat": "tool_policy_cases.policy_workflows",
    "mysql.mysql_catalog_team": "catalog_team.run",
    "mysql.mysql_contracts": """
        agent_canvas_routes.main agent_preprocessors.run agent_workspace.main api_assets_acceptance.run
        catalog_operations.cases quality_chain.run runtime_acceptance.core runtime_acceptance.graph_limits
        source_validation.exercise team_acceptance.run team_evidence.run workflow_degradation.run""",
    "mysql.mysql_quality": """
        quality_crosscheck.hash_promotion quality_crosscheck.identity quality_crosscheck.review_boundaries
        quality_guard_replay.run quality_missing_input.run quality_provider_evidence.run quality_responses.run quality_responses_replay.run
        quality_review_control.run quality_review_integrity.run quality_review_knowledge.mixed
        quality_review_knowledge.serving_versions quality_review_knowledge.tags quality_review_paths.promotion
        quality_review_paths.two_paths quality_review_runtime.run inspection.run repairs.run replay.run
        admission.shared_knowledge admission.table_attribution experiments.run""",
    "quality.provenance.quality_evidence_mysql": """
        quality_knowledge_evidence.run quality_outcome_evidence.run quality_review_knowledge.serving_versions
        quality_tool_evidence.run outcomes.run""",
    "quality.provenance.quality_tool_evidence": "quality_tool_policy.run quality_guard_replay.run",
}

# 以对外稳定的检查 ID 验收，文件移动不应影响命令选择、失败重跑或已发布的开发手册。
REQUIRED_JOBS = {
    "implementation": """
        ci_inputs_test toolcall-source fixture_isolation model_settings tool_call_compat tool_execution knowledge_sheet_import verify_cli_test
        verify_cli_test.quick runtime_acceptance check run_capacity team_matrix""",
    "quality": """
        foundation us1 us2 us3 us5 us6 us7 us8 chain faults load partner_contract provider_evidence
        responses responses_replay missing_input stage_safety outcome_evidence tool_evidence knowledge_evidence
        review_control review_integrity review_runtime review_knowledge review_desktop review_control_ui desktop""",
    "mysql": "mysql_contracts mysql_quality team_matrix run_capacity tool_execution knowledge_sheet_import",
    "phase1": """
        browser_fixture_scope_test knowledge_acceptance phase1_conversation phase1_conversation_ui phase1_quality phase1_draft
        phase1_draft_coverage phase1_draft_order phase1_operations phase1_waiting phase1_retention_events
        phase1_retention_reviews phase1_promotion_chain phase1_resources phase1_trace quality_aftercare_matrix""",
    "versions": "phase2_versions phase2_lifecycle phase2_desktop",
    "product": """
        model_settings product_directory product_canvas agent_editor_recovery product_actions product_canvas_continuity
        product_desktop product_forms product_governance""",
    "native": "functions_acceptance phase1_resources us4",
}


def dependencies(tree):
    """包含函数内的惰性导入。展开别名以识别反向引用。"""
    loaders = {"__import__", "import_module"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "importlib":
            loaders.update(alias.asname for alias in node.names if alias.name == "import_module" and alias.asname)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and node.args:
            name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
            if name in loaders and isinstance(node.args[0], ast.Constant):
                target = node.args[0].value
                if isinstance(target, str):
                    yield node.lineno, target
        if isinstance(node, ast.Import):
            for target in node.names:
                yield node.lineno, target.name
        if isinstance(node, ast.ImportFrom):
            for target in node.names:
                yield node.lineno, "." * node.level + (node.module or "") + "." + target.name


def boundary_errors(name, tree):
    allowed = COMPOSITIONS.get(name.removeprefix("suites."), "").split()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr not in {"append", "insert", "extend", "remove", "pop", "clear"}:
                continue
            target = node.func.value
        elif isinstance(getattr(node, "ctx", None), (ast.Store, ast.Del)):
            target = node.value if isinstance(node, ast.Subscript) else node
        else:
            continue
        if isinstance(target, ast.Attribute) and target.attr == "path" and isinstance(target.value, ast.Name):
            if target.value.id == "sys":
                yield f"{name}:{node.lineno} 请以 tests 包或文件位置导入，避免修改全局模块搜索路径"
    for line, target in dependencies(tree):
        if target.startswith("."):
            yield f"{name}:{line} 请用 tests 包绝对导入，避免路径重排改变行为"
        if target.startswith("tests.suites.") or target == "tests.suites":
            entry = ".".join(target.split(".")[-2:])
            if entry not in allowed:
                yield f"{name}:{line} 不应导入 {target}，请把共用操作提取到 tests.support"
        if name.startswith("support.") and target.startswith("tests.quality_acceptance"):
            yield f"{name}:{line} 公共夹具不能依赖聚合入口"


def check_cycles(edges):
    """入口和路径常量分别建点，夹具还须检查跨子目录的相互引用。"""
    files = TopologicalSorter()
    fixtures = TopologicalSorter()
    for source, target in edges:
        files.add(source, target)
        if source.startswith("tests.support.") and target.startswith("tests.support."):
            left, right = source.rpartition(".")[0], target.rpartition(".")[0]
            if left != right:
                fixtures.add(left, right)
    files.prepare()
    fixtures.prepare()


def quality_errors(modules, groups, files):
    selected = set(groups["full"])
    expected = set(REQUIRED_JOBS["quality"].split()) | {"us4"}
    for key in sorted(expected - selected):
        yield f"遗漏质量用例 {key}"
    if set(modules) != selected or len(set(modules.values())) != len(modules):
        yield "每个质量检查编号应当只对应一个独立模块"
    for key, module in modules.items():
        if module not in files:
            yield f"{key} 缺少测试模块 {module}"
        elif "run" not in files[module]:
            yield f"{key} 缺少 run 入口 {module}"
    if set(groups["portable"]) != selected - {"us4"}:
        yield "portable 应覆盖除原生函数检查 us4 外的所有质量用例"


class SuiteLayoutTest(unittest.TestCase):
    def test_no_test_module_used_as_a_fixture(self):
        violations = []
        modules = {".".join(p.relative_to(BACKEND).with_suffix("").parts) for p in TESTS.rglob("*.py")}
        edges = []
        for path in sorted(TESTS.rglob("*.py")):
            name = ".".join(path.relative_to(TESTS).with_suffix("").parts)
            tree = ast.parse(path.read_text(), filename=str(path))
            violations.extend(boundary_errors(name, tree))
            for line, target in dependencies(tree):
                if not target.startswith("tests."):
                    continue
                module = target if target in modules else target.rpartition(".")[0]
                self.assertIn(module, modules, f"{name}:{line} 无法解析 {target}")
                edges.append(("tests." + name, module))
        self.assertEqual([], violations)
        for module, key in (("tests.quality_acceptance", "MODULES"), ("tests.suites.integrations.tool_execution", "SUITES")):
            entry = BACKEND / (module.replace(".", "/") + ".py")
            registry = runpy.run_path(str(entry))[key]
            edges.extend((module, target) for target in registry.values())
        check_cycles(edges)

    def test_fixture_cycles_even_when_modules_are_different(self):
        with self.assertRaises(CycleError):
            check_cycles([("one", "two"), ("two", "one")])
        with self.assertRaises(CycleError):
            check_cycles([
                ("tests.support.quality.orders", "tests.support.release.stages"),
                ("tests.support.release.report", "tests.support.quality.gates"),
            ])

    def test_invalid_imports_even_inside_functions(self):
        samples = [
            ("support.quality.refund", "from tests.suites.quality.inspection import run"),
            ("support.models.echo", "from tests import suites"),
            ("support.session", "import tests.quality_acceptance as quality"),
            ("support.order", "from importlib import import_module as load\nload('tests.suites.quality.orders')"),
            ("support.deploy", "sys.path.insert(0, 'tests')"),
            ("suites.agents.session", "def prepare():\n    import tests.suites.quality.inspection as q"),
            ("suites.mysql.mysql_quality", "from tests.suites.quality.inspection import publish"),
        ]
        for name, source in samples:
            with self.subTest(name=name):
                self.assertTrue(list(boundary_errors(name, ast.parse(source))))
        self.assertEqual([], list(boundary_errors(
            "suites.mysql.mysql_quality", ast.parse("from tests.suites.quality.inspection import run as check"))))

    def test_quality_entrypoints(self):
        runner = runpy.run_path(str(TESTS / "quality_acceptance.py"))
        modules = runner["MODULES"]
        groups = runner["groups"]
        files = {}
        for file in (TESTS / "suites/quality").rglob("*.py"):
            module = ".".join(file.relative_to(BACKEND).with_suffix("").parts)
            files[module] = {n.name for n in ast.parse(file.read_text()).body if isinstance(n, ast.FunctionDef)}
        self.assertEqual([], list(quality_errors(modules, groups, files)))
        self.assertTrue(list(quality_errors({**modules, "us2": "tests.suites.missing"}, groups, files)))
        self.assertTrue(list(quality_errors(modules, {**groups, "portable": ["us1"]}, files)))
        self.assertTrue(list(quality_errors(modules, groups, {**files, modules["us7"]: set()})))

    def test_quality_file_and_module_entrypoints_agree(self):
        # 静态契约用例无需服务包或外部平台，可以在公开输入检查时直接验证。
        common = ["--suite", "partner_contract", "--report", "result.json"]
        with tempfile.TemporaryDirectory() as tmp:
            result = Path(tmp) / "result.json"
            subprocess.run([sys.executable, "-I", "-B", str(TESTS / "quality_acceptance.py"), *common],
                           cwd=tmp, check=True, capture_output=True, timeout=15)
            legacy = json.loads(result.read_text())["partner_contract"]
            result = Path(tmp) / "module-result.json"
            subprocess.run([sys.executable, "-B", "-m", "tests.quality_acceptance",
                            "--suite", "partner_contract", "--report", str(result)],
                           cwd=BACKEND, check=True, capture_output=True, timeout=15)
            current = json.loads(result.read_text())["partner_contract"]
        self.assertTrue(legacy["passed"] and current["passed"])
        self.assertEqual(legacy["details"], current["details"])
        self.assertEqual(0, current["details"]["networkRequests"])

    def test_tool_dispatch_coverage(self):
        registry = runpy.run_path(str(TESTS / "suites/integrations/tool_execution.py"))["SUITES"]
        self.assertEqual({"rules", "operations", "answers"}, set(registry))
        for name, module in registry.items():
            self.assertEqual(f"tests.suites.integrations.tool_dispatch.{name}", module)
            source = BACKEND / (module.replace(".", "/") + ".py")
            functions = {n.name for n in ast.parse(source.read_text()).body if isinstance(n, ast.FunctionDef)}
            self.assertIn("run", functions, module)

    def test_unchanged_case_ids_on_both_ci_platforms(self):
        path_before = list(sys.path)
        with patch.dict(sys.modules, {"ci": object()}):
            verify = runpy.run_path(str(HELM / "deploy/verify.py"))
        self.assertEqual(path_before, sys.path)
        required = {f"ci.{job}.{name}" for job, names in REQUIRED_JOBS.items() for name in names.split()}
        required.update(["quick", *(f"R{n:02}" for n in range(1, 18))])
        required.update("R08-draft_coverage R08-draft_order R11-waiting R12-retention_events "
                        "R12-retention_reviews R13-promotion_chain".split())
        for system in ("Darwin", "Linux"):
            with self.subTest(system=system), patch.object(verify["platform"], "system", return_value=system):
                checks = list(verify["catalog"]())
                ids = {item.key for item in checks}
                self.assertEqual(len(ids), len(checks))
                self.assertEqual(set(), required - ids)
                self.assertEqual(system == "Linux", "ci.mysql.repair" in ids)
                for item in checks:
                    self.assertTrue((BACKEND / item.source).is_file(), f"{item.key} 缺少 {item.source}")

    def test_shell_and_browser_targets_exist(self):
        shell = (BACKEND / "deploy/check.sh").read_text()
        calls = re.findall(r"^\s*run_test\s+([\w.]+)", shell, re.MULTILINE)
        required = """
            static_contracts runtime_acceptance breakpoint_acceptance source_validation agent_canvas_routes
            agent_preprocessors workflow_degradation agent_sources workflow_revision_status routing_boundaries
            agent_session_guard request_index transaction_events mobility_routing mobility_sessions
            catalog_acceptance catalog_schema knowledge_paging replay_session quality_review_paths
            agent_workspace api_assets_acceptance functions_acceptance knowledge_acceptance quality_acceptance
        """
        self.assertEqual(set(), set(required.split()) - {name.split(".")[-1] for name in calls})
        for name in calls:
            self.assertTrue((TESTS / (name.replace(".", "/") + ".py")).is_file(), name)
        edges = []
        for script in (TESTS / "browser").rglob("*.cjs"):
            for link in re.findall(r"""require(?:\.resolve)?\(["'](\.[^"']+\.cjs)["']\)""", script.read_text()):
                target = (script.parent / link).resolve()
                self.assertTrue(target.is_relative_to(TESTS / "browser") and target.is_file(), f"{script} 依赖 {link}")
                edges.append((str(script), str(target)))
        check_cycles(edges)


if __name__ == "__main__":
    unittest.main()

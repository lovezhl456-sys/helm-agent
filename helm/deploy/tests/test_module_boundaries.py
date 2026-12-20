"""目录职责、反向引用及服务包残留的最小反例。常规检查无需模型或 Java 环境。"""
from collections import Counter
import importlib.util
from pathlib import Path
import tempfile
import unittest


HELM = Path(__file__).resolve().parents[2]
script = HELM / "backend/deploy/module_boundaries.py"
spec = importlib.util.spec_from_file_location("helm_boundaries", script)
modules = importlib.util.module_from_spec(spec)
spec.loader.exec_module(modules)


class ModuleBoundaryTest(unittest.TestCase):
    def test_source_packages(self):
        _, edges, _, errors = modules.source_graph(modules.JAVA)
        self.assertIn(("persistence", "core"), edges)
        self.assertEqual([], errors + list(modules.graph_errors(edges)))

    def test_directory_ownership(self):
        # 只统计直接业务源码。固定来源快照、模型素材和数据文件按各自清单维护。
        areas = [modules.JAVA, HELM / "backend/tests", HELM / "frontend"]
        counts = Counter()
        for area in areas:
            for file in area.rglob("*"):
                if file.suffix not in {".java", ".py", ".cjs", ".css", ".js"}:
                    continue
                counts[file.parent] += 1
                if area.name == "frontend":
                    owner = file.relative_to(area).parts
                    self.assertIn(owner[0], {"shared", "features"}, file.name)
                    self.assertGreaterEqual(len(owner), 3, file.name)
        for directory, size in counts.items():
            with self.subTest(directory=directory.relative_to(HELM)):
                self.assertLess(size, 20, "请复核目录职责并记录拆分理由或明确的例外")

    def test_rejects_back_edges_with_cycle_path(self):
        errors = list(modules.graph_errors({
            ("quality", "agent"), ("agent", "execution"), ("execution", "quality"),
            ("persistence", "agent"), ("core", ""), ("workflow", "core"),
        }))
        self.assertIn("包依赖成环 agent → execution → quality → agent", errors)
        self.assertIn("persistence 不得依赖 agent", errors)
        self.assertIn("core 不得反向依赖 Application", errors)
        self.assertTrue(any("执行器" in error for error in errors))
        self.assertEqual([], list(modules.graph_errors({("execution", "execution.trace")})))

    def test_rejects_unowned_sources_and_public_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "Application.java").write_text("package local.modelui;\nclass Application {}")
            (root / "Loose.java").write_text("package local.modelui;\nclass Loose {}")
            (root / "core").mkdir()
            (root / "core/Bad.java").write_text(
                "package local.modelui.other;\n"
                "import local.modelui.agent.*;\n"
                "import local.modelui.Missing;\n"
                "class Bad {\n    public static String state;\n}\n"
            )
            _, _, _, errors = modules.source_graph(root)
        for expected in ["Loose", "包声明", "明确导入", "Missing", "可写字段"]:
            self.assertTrue(any(expected in error for error in errors), errors)

    def test_public_types_need_external_callers(self):
        output = """
            local.modelui.agent.Outer$Rule -> local.modelui.workflow.Validation$Result classes
            local.modelui.agent.Outer -> local.modelui.agent.Internal classes
        """
        edges, referenced = modules.binary_dependencies(output)
        self.assertEqual({("agent", "workflow")}, edges)
        self.assertEqual({"workflow.Validation"}, referenced)
        errors = list(modules.visibility_errors({"Application", "agent.Internal", "workflow.Validation"}, referenced))
        self.assertEqual(["agent.Internal 没有跨包引用，应收回为包内可见"], errors)

    def test_stale_classes_are_not_a_successful_migration(self):
        errors = list(modules.class_errors({"execution.Engine"}, {"Engine"}))
        self.assertEqual(len(errors), 2)
        self.assertIn("缺少 execution.Engine", errors[0])
        self.assertIn("过期或未知的类 Engine", errors[1])

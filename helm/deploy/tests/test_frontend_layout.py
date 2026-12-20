"""从实际页面及小型临时站点核对模块路径，不启动浏览器或在线服务。"""
import importlib.util
from html.parser import HTMLParser
from pathlib import Path
import tempfile
import unittest
from urllib.parse import urlsplit
from unittest.mock import patch


script = Path(__file__).resolve().parents[1] / "check-layout.py"
spec = importlib.util.spec_from_file_location("helm_layout", script)
layout = importlib.util.module_from_spec(spec)
spec.loader.exec_module(layout)


class DeliveryTest(unittest.TestCase):
    def test_desktop_entrypoints(self):
        audit = layout.Audit()
        audit.web()
        self.assertEqual([], audit.errors)
        pages = set(layout.FRONT.glob("*.html"))
        # 只固定外部书签依赖的公开地址，不固定模块目录、脚本版本或加载数量。
        public_pages = set((
            "index agents apis functions knowledge logs mcp models operations "
            "overview quality resources team templates workflows"
        ).split())
        self.assertLessEqual(public_pages, {page.stem for page in pages})
        self.assertEqual(len(pages), audit.count["htmlFiles"])
        self.assertTrue(pages.issubset(audit.required))
        self.assertIn(layout.REPO / "AGENTS.md", layout.ROOT_DOCS)

    def test_deferred_script_order(self):
        # 编辑器须在共享画布首次连接前监听装配事件。质量工作台和工具规则也依赖普通脚本的先后顺序。
        class Scripts(HTMLParser):
            def __init__(self, page):
                super().__init__()
                self.names = []
                self.feed((layout.FRONT/page).read_text())
                self.close()

            def handle_starttag(self, tag, attrs):
                fields = dict(attrs)
                if tag == "script" and "src" in fields and "defer" in fields and "async" not in fields:
                    self.names.append(Path(urlsplit(fields["src"]).path).name)

        for page, sequence in (
            ("index.html", ("canvas-instruments.js", "canvas-controls.js", "canvas.js")),
            ("index.html", ("node-assets.js", "editor.js", "app.js")),
            ("quality.html", ("quality-api.js", "quality.js", "quality-replay.js")),
        ):
            with self.subTest(page=page, sequence=sequence):
                names = Scripts(page).names
                self.assertEqual(list(sequence), [name for name in names if name in sequence])


class FrontendLayoutTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve()
        self.root = self.repo / "helm"
        self.front = self.root / "frontend"
        self.front.mkdir(parents=True)
        paths = patch.multiple(layout, REPO=self.repo, ROOT=self.root, FRONT=self.front)
        paths.start()
        self.addCleanup(paths.stop)

    def put(self, relative, text=""):
        path = self.front / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def inspect_site(self):
        audit = layout.Audit()
        audit.web_entries()
        return audit

    def test_module_imports_and_page_urls_use_different_bases(self):
        self.put("logs.html", '<script src="./features/logs/list.js?v=1"></script>')
        self.put("agents.html")
        self.put("features/logs/list.js", """
            location.href = "./agents.html?from=logs";
            if (!location.pathname.endsWith("/logs.html")) returnToLogs();
            import("./sessions.js");
            import("../../shared/canvas/view.js?v=2");
        """)
        self.put("features/logs/sessions.js")
        self.put("shared/canvas/view.js", 'import { project } from "./path.mjs"')
        self.put("shared/canvas/path.mjs")
        audit = self.inspect_site()
        self.assertEqual([], audit.errors)
        self.assertEqual(4, audit.count["reachableAssets"])

    def test_stale_import_does_not_fall_back_to_page_root(self):
        self.put("index.html", '<script src="./canvas.js"></script><script src="./logs/list.js"></script>')
        self.put("canvas.js")
        self.put("logs/list.js", '\nimport("./canvas.js?v=old")')
        audit = self.inspect_site()
        self.assertEqual(len(audit.errors), 1)
        self.assertIn("logs/list.js:2", audit.errors[0])
        self.assertIn("找不到引用 ./canvas.js", audit.errors[0])

    def test_moved_stylesheet_does_not_rebase_its_images_to_the_page(self):
        self.put("index.html", '<link rel="stylesheet" href="features/logs/page.css">')
        self.put("images/icon.svg")
        self.put("features/logs/page.css", "i {background-image: url(./images/icon.svg)}")
        audit = self.inspect_site()
        self.assertEqual(len(audit.errors), 1)
        self.assertIn("features/logs/page.css:1", audit.errors[0])
        self.assertIn("找不到引用 ./images/icon.svg", audit.errors[0])

    def test_stylesheets_and_inline_resources(self):
        self.put("index.html", """
            <link rel="stylesheet" href="features/list/page.css">
            <style>@import "shared/colors.css";</style>
            <div style="background:url('./images/sample.png')"></div>
            <script type="module">import("./features/list/index.js")</script>
        """)
        self.put("features/list/index.js")
        self.put("features/list/page.css", """
            @import url("../../shared/base.css?v=2");
            article { background: url("../../images/page icon.png") }
        """)
        self.put("shared/base.css")
        self.put("shared/colors.css")
        self.put("images/sample.png")
        self.put("images/page icon.png")
        audit = self.inspect_site()
        self.assertEqual([], audit.errors)
        self.assertEqual(4, audit.count["reachableAssets"])
        self.assertEqual(6, audit.count["staticReferences"])

    def test_shared_resources_cannot_import_pages(self):
        self.put("index.html", '<script src="./shared/core.js"></script><link href="./shared/base.css">')
        self.put("shared/core.js", 'import("../features/tools/editor.js")')
        self.put("shared/base.css", '@import "../features/tools/editor.css";')
        self.put("features/tools/editor.js")
        self.put("features/tools/editor.css")
        errors = self.inspect_site().errors
        self.assertEqual(2, len(errors))
        self.assertTrue(all("共享资源不能依赖页面模块" in error for error in errors))

    def test_shared_code_cannot_read_feature_globals(self):
        self.put("index.html", '<script src="./features/view.js"></script><script src="./shared/api.js"></script>')
        self.put("features/view.js", 'window.PageView = {}; window.sessionChanged = true;')
        self.put("shared/api.js", 'globalThis.PageView.render(); window.sessionChanged = false;')
        errors = self.inspect_site().errors
        self.assertEqual(1, len(errors))
        self.assertIn("共享脚本不能读取页面专用全局对象 PageView", errors[0])
        self.put("shared/api.js", 'window.sessionChanged = false; window.API = {read(){}};')
        self.assertEqual([], self.inspect_site().errors)

    def test_nested_page_cannot_disappear_from_root_checks(self):
        self.put("index.html")
        self.put("features/agents.html", '<script src="./missing.js"></script>')
        errors = "\n".join(self.inspect_site().errors)
        self.assertIn("HTML 入口须保留在前端根目录", errors)
        self.assertIn("找不到引用 ./missing.js", errors)

    def test_unreachable_cycle(self):
        self.put("index.html")
        self.put("features/a.js", 'import("./b.js")')
        self.put("features/b.js", 'import("./a.js")')
        audit = self.inspect_site()
        self.assertEqual(audit.count["reachableAssets"], 0)
        self.assertEqual(len(audit.errors), 2)
        self.assertTrue(all("从 HTML 入口无法加载" in error for error in audit.errors))

    def test_reject_out_of_tree_resources(self):
        (self.root / "private.js").write_text("")
        for markup in (
            '<script src="%2e%2e/private.js"></script>',
            '<script>import("../private.js")</script>',
            '<style>@import url("../private.js");</style>',
            '<script src="//example.org/out.js"></script>',
            '<script>import("https://example.org/out.js")</script>',
        ):
            with self.subTest(markup=markup):
                self.put("index.html", markup)
                audit = self.inspect_site()
                self.assertTrue(audit.errors)
                self.assertNotIn(self.root / "private.js", audit.required)

    def test_root_spec_can_link_into_helm_but_not_sibling_projects(self):
        guide = self.repo / "AGENTS.md"
        guide.write_text("[约定](helm/docs/guide.md#入口)")
        target = self.root / "docs/guide.md"
        target.parent.mkdir()
        target.write_text("# 入口\n[规范](../../AGENTS.md)")
        self.put("index.html")
        with patch.multiple(layout, ROOT_DOCS=(guide,), REPO_FILES=(guide,)):
            audit = layout.Audit()
            audit.markdown()
            self.assertEqual([], audit.errors)
            self.assertEqual(audit.count["markdownReferences"], 2)
            (self.repo / "other.md").write_text("")
            guide.write_text("[工作区](other.md)")
            audit = layout.Audit()
            audit.markdown()
            self.assertIn("超出项目范围", audit.errors[0])

"""切换编排使用真实清单比较与文件写入。所有 Compose、HTTP 请求均替换为隔离测试输入。"""
import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


def load(name):
    spec = spec_from_file_location("helm_" + name, Path(__file__).resolve().parents[1] / (name + ".py"))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


release = load("release")
with patch.dict(sys.modules, release=release):
    switch = load("switch")

PRIMARY, EXTRA = 18081, 28081
PATH = "/practice/model-ui/"
EXPERIMENT = dict(id="11111111-1111-4111-8111-111111111111", agentId="agent", status="active",
                  activeBps=100, currentStageId="first", routingMode="user", epoch=7,
                  baselineReleaseId="baseline", candidateReleaseId="candidate", policyRevision=2,
                  revision=3, sourceRevision=4)


def manifest(version):
    tags = {role: f"{role}:{version}" for role in switch.ROLES}
    images = {role: {"id": tag} for role, tag in tags.items()}
    images.update(mysql={"id": "db"}, nginx={"id": "gateway"})
    inputs = {"helm/frontend/index.html": hashlib.sha256(version.encode()).hexdigest()}
    return dict(sourceCommit=version, tags=tags, images=images, inputs=inputs)


class SwitchTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.private = Path(folder.name)
        self.old = manifest("old")
        self.new = manifest("new")
        self.active = self.private / "release.json"
        self.active.write_text(json.dumps(self.old))
        target = self.private / "target.json"
        target.write_text(json.dumps(self.new))
        self.profile = self.private / "env"
        self.original = "".join(f"export HELM_{name.upper()}_IMAGE={tag}\n" for name, tag in self.old["tags"].items())
        self.profile.write_text(self.original)
        env = {"HELM_PORT": str(PRIMARY), "HELM_BACKEND_IMAGE": "backend:old", "HELM_FRONTEND_IMAGE": "frontend:old"}
        self.enterContext(patch.dict(os.environ, env))
        self.enterContext(patch.object(release, "MANIFEST", target))
        self.enterContext(patch.object(release, "inspect_image", side_effect=lambda tag: {"id": tag}))
        self.enterContext(patch.object(switch, "before_stop", return_value="db"))
        self.enterContext(patch.object(switch, "check_images"))
        self.enterContext(patch.object(switch, "inspect", return_value={"State": {"Health": {"Status": "healthy"}}}))
        self.enterContext(patch.object(switch, "queues"))
        self.enterContext(patch.object(switch, "unlocked"))
        self.commands = self.enterContext(patch.object(switch, "command"))
        self.compose = self.enterContext(patch.object(switch, "compose", side_effect=self.change))
        self.enterContext(patch.object(switch, "get", side_effect=self.read))
        self.requests = []
        self.content = {}
        self.experiments = {}
        self.phase = "preflight"
        self.options = SimpleNamespace(apply=None, entry_port=EXTRA,
                                       experiment=EXPERIMENT["id"], bps=100)
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.errors = self.enterContext(contextlib.redirect_stderr(io.StringIO()))

    def change(self, action, *args, **kwargs):
        if action == "up":
            self.phase = "new" if "env" in kwargs else "restore"

    def read(self, port, url):
        self.requests.append((self.phase, port, url))
        key = self.phase, port
        if url == PATH + "index.html":
            return self.content.get(key, b"new" if self.phase == "new" else b"old")
        if url == "/api/model-ui/v1/quality/experiments/" + EXPERIMENT["id"]:
            return json.dumps(self.experiments.get(key, EXPERIMENT)).encode()
        self.fail("非预期请求 " + url)

    def unchanged(self):
        self.assertEqual(self.old, json.loads(self.active.read_text()))
        self.assertEqual(self.original, self.profile.read_text())

    def test_stale_assets_abort_before_stop(self):
        for port in [PRIMARY, EXTRA]:
            with self.subTest(port=port):
                self.content = {("preflight", port): b"stale"}
                with self.assertRaisesRegex(ValueError, f"预检端口 {port}.*静态资源"):
                    switch.switch(self.private, self.options)
                self.compose.assert_not_called()
                self.unchanged()

    def test_experiment_must_match_requested_id_ratio_and_each_other(self):
        for field, value in [("id", "other"), ("status", "paused"), ("activeBps", 101),
                             ("candidateReleaseId", "different"), ("revision", 4)]:
            with self.subTest(field=field):
                self.experiments["preflight", EXTRA] = dict(EXPERIMENT, **{field: value})
                with self.assertRaisesRegex(ValueError, f"预检端口 {EXTRA}.*实验"):
                    switch.switch(self.private, self.options)
                self.compose.assert_not_called()
                self.unchanged()

    def test_both_ports_checked_on_success(self):
        self.options.apply = "new"
        switch.switch(self.private, self.options)
        self.assertEqual(self.new, json.loads(self.active.read_text()))
        self.assertEqual(self.original.replace(":old", ":new"), self.profile.read_text())
        self.assertEqual(self.requests, [(phase, port, path)
            for phase in ("preflight", "new") for port in (PRIMARY, EXTRA)
            for path in (PATH + "index.html", "/api/model-ui/v1/quality/experiments/" + EXPERIMENT["id"])])

    def test_no_experiment_and_duplicate_port(self):
        self.options.bps = self.options.experiment = None
        for entry in [None, PRIMARY]:
            with self.subTest(entry=entry):
                self.requests.clear()
                self.options.entry_port = entry
                switch.switch(self.private, self.options)
                self.assertEqual(self.requests, [("preflight", PRIMARY, PATH + "index.html")])
        self.options.entry_port = 0
        with self.assertRaisesRegex(ValueError, "端口"):
            switch.switch(self.private, self.options)
        self.unchanged()

    def test_bad_main_port_after_apply_restores_both(self):
        self.options.apply = "new"
        self.content["new", PRIMARY] = b"old"
        with self.assertRaisesRegex(ValueError, f"切换后端口 {PRIMARY}.*静态资源"):
            switch.switch(self.private, self.options)
        self.assertEqual([port for phase, port, _ in self.requests if phase == "restore"],
                         [PRIMARY, PRIMARY, EXTRA, EXTRA])
        self.assertIn("旧应用入口已恢复", self.errors.getvalue())
        self.unchanged()

    def test_both_ports_cannot_silently_move_to_same_different_experiment(self):
        self.options.apply = "new"
        for port in (PRIMARY, EXTRA):
            self.experiments["new", port] = dict(EXPERIMENT, epoch=8)
        with self.assertRaisesRegex(ValueError, f"切换后端口 {PRIMARY}.*实验"):
            switch.switch(self.private, self.options)
        self.assertEqual("restore", self.phase)
        self.unchanged()

    def test_recovery_requires_both_assets_and_experiment_to_be_restored(self):
        self.options.apply = "new"
        self.content["new", EXTRA] = b"old"
        for port, kind in ((PRIMARY, "静态资源"), (EXTRA, "实验")):
            with self.subTest(port=port):
                self.phase = "preflight"
                self.content.pop(("restore", PRIMARY), None)
                if kind == "静态资源":
                    self.content["restore", port] = b"new"
                else:
                    self.experiments["restore", port] = dict(EXPERIMENT, revision=5)
                with self.assertRaisesRegex(ValueError, f"恢复后端口 {port}.*{kind}"):
                    switch.switch(self.private, self.options)
                self.assertNotIn("旧应用入口已恢复", self.errors.getvalue())
                self.unchanged()

    def test_old_and_new_component_paths_are_both_verified(self):
        digest = hashlib.sha256(b"new").hexdigest()
        alias = PATH + "model-ui.js"
        current = PATH + "shared/model/model-ui.js"
        for entry, paths in [("model-ui.js", [alias]), ("shared/model/model-ui.js", [current, alias])]:
            with self.subTest(entry=entry):
                inputs = {"helm/frontend/" + entry: digest}
                with patch.object(switch, "get", return_value=b"new") as receive:
                    switch.verify_port(PRIMARY, {"inputs": inputs})
                    self.assertEqual(paths, [call.args[1] for call in receive.call_args_list])
                self.assertEqual(len(paths), len(release.frontend_payload(inputs)))
        with patch.object(switch, "get", side_effect=lambda _, path: b"stale" if path == alias else b"new"):
            with self.assertRaisesRegex(ValueError, "静态资源.*model-ui.js"):
                switch.verify_port(PRIMARY, {"inputs": {"helm/frontend/shared/model/model-ui.js": digest}})

    def test_duplicate_component_paths_cannot_hide_inconsistent_digests(self):
        files = {"helm/frontend/model-ui.js": "old", "helm/frontend/shared/model/model-ui.js": "new"}
        with self.assertRaisesRegex(ValueError, "冲突"):
            release.frontend_payload(files)
        files["helm/frontend/model-ui.js"] = "new"
        self.assertEqual(list(release.frontend_payload(files).values()), ["new", "new"])


if __name__ == "__main__":
    unittest.main()

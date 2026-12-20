"""首装配置只写入独立临时目录，Docker 和镜像均由本地测试替身提供。"""
import contextlib
import io
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
import shlex
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


def deploy_script(name):
    file = Path(__file__).resolve().parents[1] / (name + ".py")
    spec = spec_from_file_location("helm_" + name, file)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


prepare = deploy_script("prepare")
release = deploy_script("release")


class FirstInstall(unittest.TestCase):
    def setUp(self):
        # prepare 命令按脚本方式运行时会导入同目录的 release。只在当前测试绑定该替身。
        self.enterContext(patch.dict(sys.modules, {"release": release}))
        old = os.umask(0o077)
        self.addCleanup(os.umask, old)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "test's instance"
        self.manifest = self.root.parent / "release.json"
        self.images = {
            name: {"id": name, "references": [name + "@sha256:" + "0" * 64]}
            for name in ("mysql", "nginx", "frontend", "backend")
        }
        self.tags = {role: role + ":test" for role in ("frontend", "backend")}
        self.manifest.write_text(json.dumps(dict(images=self.images, tags=self.tags)))
        self.enterContext(patch.dict(os.environ, COMPOSE_PROJECT_NAME="helm_demo", HELM_PORT="18081"))
        self.enterContext(patch.object(release, "MANIFEST", self.manifest))
        self.docker = self.enterContext(patch.object(release, "docker", return_value=""))
        self.inspect = self.enterContext(patch.object(release, "inspect_image",
            side_effect=lambda ref: self.images[ref.split("@")[0].split(":")[0]]))
        self.strict = self.enterContext(patch.object(prepare.subprocess, "run"))
        self.socket = self.enterContext(patch.object(prepare.socket, "socket"))

    def test_single_user_and_team(self):
        for team in (False, True):
            with self.subTest(team=team):
                root = self.root / ("team" if team else "basic")
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    prepare.from_release(root, team)
                self.assertEqual(self.strict.call_args.args[0][-1], "--strict")
                self.assertTrue(self.strict.call_args.kwargs["check"])
                self.assertEqual((root / "release.json").read_bytes(), self.manifest.read_bytes())
                self.assertEqual(stat.S_IMODE(root.stat().st_mode), 0o700)
                self.assertEqual(stat.S_IMODE((root / "env").stat().st_mode), 0o600)
                profile = (root / "env").read_text()
                env = dict(shlex.split(line)[1].split("=", 1) for line in profile.splitlines())
                self.assertEqual(env["HELM_PRIVATE_DIR"], str(root.resolve()))
                self.assertEqual(env["HELM_TEAM_FILE"], "/run/secrets/team" if team else "")
                self.assertEqual(env["HELM_ALLOWED_ORIGINS"], "")
                self.assertEqual(env["HELM_MYSQL_IMAGE"], self.images["mysql"]["references"][0])
                self.assertEqual(env["HELM_BACKEND_IMAGE"], self.tags["backend"])
                self.assertEqual((root / "serving/team").exists(), team)
                sensitive = [(root / item).read_text() for item in ("serving/vault.key", "mysql/root", "mysql/schema")]
                if team:
                    sensitive.append((root / "serving/team").read_text())
                for secret in sensitive:
                    self.assertTrue(secret and secret not in profile + output.getvalue())
                with self.assertRaises(SystemExit):
                    prepare.from_release(root)
                self.assertEqual((root / "env").read_text(), profile)

    def test_invalid_destination(self):
        for path in (Path("relative"), prepare.ROOT / "local", self.root.parent):
            with self.assertRaises(SystemExit):
                prepare.from_release(path)
        with patch.dict(os.environ, HELM_PORT="70000"), self.assertRaises(SystemExit):
            prepare.from_release(self.root)
        self.docker.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_collision(self):
        for result in ("container", "helm_demo_mysql_data"):
            self.docker.side_effect = [result] if result == "container" else ["", "", result]
            with self.assertRaises(SystemExit):
                prepare.from_release(self.root)
            self.assertFalse(self.root.exists())
        self.strict.assert_not_called()

    def test_busy_port(self):
        self.socket.return_value.__enter__.return_value.bind.side_effect = OSError
        with self.assertRaises(OSError):
            prepare.from_release(self.root)
        self.assertFalse(self.root.exists())

    def test_wrong_image(self):
        self.inspect.side_effect = lambda ref: {"id": "other"}
        with self.assertRaises(ValueError):
            prepare.from_release(self.root)
        self.assertFalse(self.root.exists())

    def test_changed_manifest(self):
        self.strict.side_effect = lambda *a, **kw: self.manifest.write_text("{}")
        with self.assertRaises(ValueError):
            prepare.from_release(self.root)
        self.assertFalse(self.root.exists())


if __name__ == "__main__":
    unittest.main()

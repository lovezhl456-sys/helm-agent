"""对照控制器、签名范围和验收清单，防止手册示例悄悄失效。全程离线。"""
from pathlib import Path
import re
import subprocess
import sys
import unittest


HELM = Path(__file__).resolve().parents[2]
JAVA = HELM / "backend/src/main/java/local/modelui"
CONTRACT = HELM / "backend/specs/009-agent-quality-loop/contracts/api.md"
# 只认本控制器直接返回 dispatch 的形式。遇到新的映射写法时要求显式更新检查。
MAPPING = re.compile(r"^\s*@(\w+)Mapping\b", re.M)
HANDLER = re.compile(
    r'@(\w+)Mapping\(\s*"([^"]+)"\s*\)\s*'
    r'[^{};@]+\{\s*return\s+dispatch\(\s*\w+\s*,\s*(\d+)\s*,\s*(\d+)\s*\);\s*\}'
)
ROW = re.compile(r"^\|\s*Q(\d+)\s*\|\s*`([A-Z]+) (/[^`]+)`\s*\|\s*(\d{3})\s*\|")


def unique_routes(entries):
    routes = {}
    for number, method, path, status in entries:
        if number in routes:
            raise ValueError(f"Q{number:02} 重复登记")
        routes[number] = (method, path, status)
    return routes


class DocumentationTest(unittest.TestCase):
    def test_quality_routes(self):
        source = (JAVA / "quality/QualityApi.java").read_text()
        handlers = HANDLER.findall(source)
        # 类级 RequestMapping 只声明公共前缀，无操作编号。
        self.assertEqual(MAPPING.findall(source), ["Request", *(h[0] for h in handlers)],
                         "存在未核对的映射，请检查 QualityApi 和 HANDLER")
        actual = unique_routes((int(op), method.upper(), path, int(status))
                               for method, path, op, status in handlers)
        self.assertNotIn(38, actual, "自动回滚只在服务端执行")
        self.assertTrue(actual)
        documented = []
        for line in CONTRACT.read_text().splitlines():
            if not re.match(r"^\|\s*Q\d+\s*\|", line):
                continue
            match = ROW.match(line)
            self.assertIsNotNone(match, line)
            op, method, path, status = match.groups()
            documented.append((int(op), method, path, int(status)))
        self.assertDictEqual(actual, unique_routes(documented))

    def test_quality_prefix_and_trusted_operations(self):
        prefix = re.search(r'\bPREFIX\s*=\s*"([^"]+)"', (JAVA / "core/ServerSettings.java").read_text())
        suffix = re.search(r'@RequestMapping\(ServerSettings.PREFIX\s*\+\s*"([^"]+)"\)',
                           (JAVA / "quality/QualityApi.java").read_text())
        reference = CONTRACT.read_text()
        self.assertIsNotNone(prefix, "请核对 ServerSettings.PREFIX")
        self.assertIsNotNone(suffix, "请核对 QualityApi 的类级映射")
        self.assertIn(f"`{prefix[1]}{suffix[1]}`", reference)
        policy = (JAVA / "quality/QualityAccess.java").read_text()
        private = re.search(r"\bPRIVATE\s*=\s*Set\.of\(([^)]+)\)", policy)
        self.assertIsNotNone(private, "请核对 QualityAccess.PRIVATE")
        signed = {int(m[1]) for row in reference.splitlines()
                  if (m := ROW.match(row)) and "**受信**" in row}
        self.assertEqual({int(op) for op in private[1].split(",")}, signed)

    def test_duplicate_cannot_hide_a_changed_route(self):
        with self.assertRaisesRegex(ValueError, "Q02"):
            unique_routes([(2, "POST", "/a", 202), (2, "POST", "/b", 202)])

    def test_documented_checks_exist(self):
        examples = (HELM / "docs/verification.md").read_text()
        ids = sorted(set(re.findall(r"--check\s+(ci\.[\w.-]+)", examples)))
        self.assertTrue(ids, "验收手册应包含按检查编号运行的示例")
        args = [sys.executable, "-B", str(HELM / "deploy/verify.py"), "list"]
        for check in ids:
            args.extend(["--check", check])
        listing = subprocess.check_output(args, text=True, cwd=HELM.parent)
        self.assertEqual(ids, sorted(row.split()[0] for row in listing.splitlines()))


if __name__ == "__main__":
    unittest.main()

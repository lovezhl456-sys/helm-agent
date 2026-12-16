"""使用现场构造的合成反例验证检查器，失败时不打印命中原文。"""
import json
import unittest
from check_public import MODEL_SAMPLE, ROOT, problems


class Publication(unittest.TestCase):
    def test_removal_boundaries(self):
        for name in ("helm/local/private", "helm/deploy/release.json", "dump.sql.gz",
                     "helm/backend/specs/sample/live.json", "trace.har", "a/.env.prod"):
            with self.subTest(name=name):
                self.assertTrue(list(problems(name, b"data")))

    def test_document(self):
        for data in (b"/Users" + b"/person/project", b"/home" + b"/example/project",
                     b"\0", b"alias" + b"@external.org", b"resp_" + b"a"*30,
                     b"sk-" + b"x"*30, b"file://%2FUsers" + b"%2Fperson%2Fdocs"):
            self.assertTrue(list(problems("README.md", data)))
        self.assertFalse(list(problems("README.md", b"user@example.invalid")))

    def test_model_sample(self):
        config = json.loads((ROOT / MODEL_SAMPLE).read_bytes())
        self.assertFalse(list(problems(MODEL_SAMPLE, json.dumps(config).encode())))
        for field in ("api_key", "proxy_url", "base_url"):
            damaged = json.loads(json.dumps(config))
            damaged["providers"]["openai"][field] = "test"
            self.assertTrue(list(problems(MODEL_SAMPLE, json.dumps(damaged).encode())))


if __name__ == "__main__":
    unittest.main()

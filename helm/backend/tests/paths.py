"""以已检出的测试包为锚点，避免依赖当前终端工作目录。"""
from pathlib import Path

TESTS = Path(__file__).resolve().parent
BACKEND = TESTS.parent
HELM = BACKEND.parent
BROWSER = TESTS / "browser"
FIXTURES = TESTS / "fixtures"
QUALITY_FIXTURES = FIXTURES / "quality"

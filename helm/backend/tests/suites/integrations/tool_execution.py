"""独立选择工具派发回归。默认执行所有后端场景，不启动现有服务。"""
import argparse
from contextlib import nullcontext
from importlib import import_module


SUITES = {
    "rules": "tests.suites.integrations.tool_dispatch.rules",
    "operations": "tests.suites.integrations.tool_dispatch.operations",
    "answers": "tests.suites.integrations.tool_dispatch.answers",
}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=SUITES, action="append")
    parser.add_argument("--mysql", action="store_true", help="在本次独立启动的临时 MySQL 8.4 上运行")
    if not __debug__:
        parser.error("请启用 Python 断言")
    options = parser.parse_args()
    if options.mysql:
        from tests.support.mysql_support import temporary_mysql
    with (temporary_mysql() if options.mysql else nullcontext()):
        for suite in options.suite or SUITES:
            import_module(SUITES[suite]).run()

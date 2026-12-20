"""加载可独立发布的出行脚本，隔离同名模块并保留样例的原始源码位置。"""
import sys
from unittest.mock import patch

from tests.paths import BACKEND
from tests.support.scripts import load_script


def load_examples():
    folder = BACKEND / "examples/mobility"
    turns = load_script(folder / "turns.py")
    confirmation = load_script(folder / "confirmation.py")
    # configure.py 也可作为独立命令运行，内部以短名称导入这两个文件。
    with patch.dict(sys.modules, turns=turns, confirmation=confirmation):
        configure = load_script(folder / "configure.py")
    scenarios = {name: load_script(folder / f"{name}.py") for name in configure.SCENARIOS}
    return configure, turns, scenarios


configure, turns, scenarios = load_examples()
branch = scenarios["branch"]
cancel = scenarios["cancel"]
complaint = scenarios["complaint"]
confirmation = configure.confirmation
dispatch = scenarios["dispatch"]
handoff = scenarios["handoff"]

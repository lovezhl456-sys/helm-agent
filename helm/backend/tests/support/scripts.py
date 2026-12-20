"""按文件加载仓内独立入口，不更改全局包搜索路径或抢占其他项目的同名模块。"""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType


def load_script(path: Path) -> ModuleType:
    spec = spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"找不到验收入口 {path}")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

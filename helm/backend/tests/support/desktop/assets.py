"""测试站点与实际站点共用子路径，资源查找只限检出的前端目录。"""
from urllib.parse import unquote

from tests.paths import HELM


PREFIX = "/practice/model-ui/"
WEB = (HELM / "frontend").resolve()


def asset_path(path):
    if not path.startswith(PREFIX):
        return None
    name = unquote(path[len(PREFIX):]) or "index.html"
    if any(part in {"", ".", ".."} for part in name.split("/")) or "\x00" in name:
        return None
    item = (WEB / name).resolve()
    if WEB not in item.parents or not item.is_file():
        return None
    return item

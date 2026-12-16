"""检查静态页面在 /practice/model-ui/ 子路径下引用的脚本和样式。"""

from html.parser import HTMLParser
from pathlib import Path
import subprocess
from urllib.parse import unquote, urlsplit

SITE = Path(__file__).resolve().parents[2] / "frontend"


class Assets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.references = []

    def handle_starttag(self, tag, attributes):
        values = dict(attributes)
        if tag == "script" and "src" in values:
            self.references.append(values["src"])
        if tag == "link" and "stylesheet" in values.get("rel", "").split():
            self.references.append(values.get("href", ""))


def main():
    pages = sorted(SITE.glob("*.html"))
    if not pages:
        raise SystemExit(f"未找到页面：{SITE}")
    scripts = set()
    for page in pages:
        parser = Assets()
        parser.feed(page.read_text(encoding="utf-8"))
        for reference in parser.references:
            url = urlsplit(reference)
            path = (page.parent / unquote(url.path)).resolve()
            if (url.scheme or url.netloc or not url.path or url.path.startswith("/")
                    or not path.is_relative_to(SITE) or not path.is_file()):
                raise SystemExit(f"{page.name}: 无效的本地资源引用 {reference}")
            if path.suffix == ".js":
                scripts.add(path)
    for script in sorted(scripts):
        result = subprocess.run(["node", "--check", str(script)])
        if result.returncode:
            raise SystemExit(result.returncode)
    print(f"静态资源检查通过，{len(pages)} 个页面，{len(scripts)} 个脚本。")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""检查 Helm 工作树和部署依赖。只读本地文件，不启动容器、不访问服务。"""
import argparse
import collections
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
# 只有这些仓库入口可被 Helm 文档跨目录引用。静态页面仍限定在前端目录内。
ROOT_DOCS = (REPO/"README.md", REPO/"SECURITY.md", REPO/"AGENTS.md")
REPO_FILES = (*ROOT_DOCS, REPO/".dockerignore", REPO/".github/workflows/helm-ci.yml")
FRONT = ROOT / "frontend"
BACK = ROOT / "backend"
SKIP = {".git", "target", "__pycache__", "node_modules", ".venv", ".pytest_cache"}
INLINE = re.compile(r'\]\(\s*(?:<([^>\n]+)>|((?:[^()\s]|\([^()\n]*\))+?))(?:\s+["\x27][^\n]*?["\x27])?\s*\)')
DEFINITION = re.compile(r'^\s{0,3}\[[^\]]+\]:\s*(?:<([^>]+)>|(\S+))')
# 只提取静态字面量。导航和 fetch 从页面解析，模块从导入者解析。
MODULE = re.compile(r"""\b(?:import\s*\(\s*|(?:import|from)\s+)["'`]([^"'`\n]+)["'`]""")
STATIC = re.compile(r"""["'`]([\w.%/-]+\.(?:html|m?js|css|json|svg|png|jpg|webp|ico|woff2?))(?:[?#][^"'`\n]*)?["'`]""")
CSS = re.compile(r"""(?:url\(\s*|@import\s+(?!\s*url\())("[^"]+"|'[^']+'|[^"'\s)]+)""", re.I)
WEB_CODE = {".js", ".mjs", ".css"}
# 现有页面由普通脚本装配。除了 import，还检查显式读取某个页面独有的全局对象。
GLOBAL = re.compile(r"\b(?:window|globalThis)\s*\.\s*([a-zA-Z_$][\w$]*)\b(\s*=(?!=))?")
# model-ui.js 供独立使用，工作台页面不加载这组自定义元素。
STANDALONE = {Path("shared/model/model-ui.js")}
ANCHOR = re.compile(r"""<(?:a|h[1-6])\s[^>]*?(?:name|id)=["']([^"']+)["']""", re.I)
LINE = re.compile(r'L(\d+)(?:-L?(\d+))?')


def directories(root, dirs):
    # 仅跳过部署私有目录，不能跳过 Java 的 local/modelui 包。
    return sorted(d for d in dirs if d not in SKIP and Path(root)/d != ROOT/"local")


def files(directory):
    for root, dirs, names in os.walk(directory):
        dirs[:] = directories(root, dirs)
        for name in sorted(names):
            if not name.startswith(".DS_") and not name.endswith(".pyc"):
                yield Path(root) / name


def relative(path):
    return os.path.relpath(path, REPO)


def git(directory, *arguments):
    return subprocess.check_output(["git", "-C", str(directory), *arguments], stderr=subprocess.PIPE).decode().strip()


def headings(text):
    result = set(ANCHOR.findall(text))
    counts = collections.Counter()
    for heading in re.findall(r'^#{1,6}\s+(.+?)\s*#*$', text, re.M):
        title = re.sub(r'\[([^\]]+)\]\([^)]+\)',r'\1',heading)
        slug = re.sub(r'[^\w -]', '', title.casefold()).strip().replace(" ", "-")
        count = counts[slug]
        counts[slug] += 1
        result.add(slug + (f"-{count}" if count else ""))
    return result


class Markup(HTMLParser):
    def __init__(self, source, audit):
        super().__init__()
        self.source, self.audit = source, audit
        self.inline = None

    def handle_starttag(self, tag, attrs):
        if tag in ("style","script"):
            self.inline = tag
        for name, value in attrs:
            if not value:
                continue
            if name in ("src", "href", "poster") or (tag == "object" and name == "data"):
                self.audit.link(self.source, self.getpos()[0], value, True)
            if name == "srcset" and not value.startswith("data:"):
                for entry in value.split(","):
                    if entry.strip():
                        self.audit.link(self.source, self.getpos()[0], entry.split()[0], True)
            if name == "style":
                self.audit.web_links(self.source, value, True, self.getpos()[0])

    def handle_endtag(self, tag):
        if self.inline == tag:
            self.inline = None

    def handle_data(self, data):
        if self.inline:
            self.audit.web_links(self.source, data, self.inline == "style", self.getpos()[0])


class Audit:
    def __init__(self):
        self.count = collections.Counter()
        self.errors = []
        self.notes = []
        self.anchors = {}
        self.required = set()
        self.references = collections.defaultdict(set)
        self.head = None

    def error(self, file, message, line=None):
        at = relative(file) + (f":{line}" if line else "")
        self.errors.append(f"{at}  {message}")

    def require(self, path, directory=False):
        if path.is_symlink() or not (path.is_dir() if directory else path.is_file()):
            self.error(path, "应为项目内的实际目录" if directory else "缺少文件或文件为软链接")
            return False
        if not directory:
            self.required.add(path)
        return True

    def layout(self):
        for base in [ROOT, FRONT, BACK, ROOT/"deploy", ROOT/"docs/deployment"]:
            if not self.require(base, True):
                continue
            try:
                repo = Path(git(base,"rev-parse","--show-toplevel")).resolve()
                commit = git(base,"rev-parse","--verify","HEAD")
                if repo != REPO or (self.head and self.head != commit):
                    self.error(base,"Git 根或 HEAD 与 Helm 项目不一致")
                self.head = commit
                self.count["gitRootsChecked"] += 1
            except (OSError, subprocess.CalledProcessError):
                self.error(base,"无法核实 Git 根和当前提交")
        for filename in ("frontend/index.html","frontend/workflows.html","backend/pom.xml",
                "deploy/frontend.Dockerfile","deploy/backend.Dockerfile","deploy/application.yaml",
                "deploy/gateway.conf","deploy/prepare.py","deploy/check-layout.py","deploy/handoff.py",
                "backend/src/main/java/local/modelui/Application.java","docs/deployment/README.md","compose.yaml","compose.external.yaml"):
            self.require(ROOT/filename)
        self.require(REPO/".dockerignore")
        for base, dirs, names in os.walk(ROOT):
            if ".git" in dirs:
                self.error(Path(base)/".git","项目交付内容不得嵌套仓库")
            dirs[:] = directories(base, dirs)
            for name in dirs+names:
                path = Path(base)/name
                if name == ".git" or path.is_symlink():
                    self.error(path,"项目交付内容不得嵌套仓库或依赖软链接")

    def link(self, source, line, value, static=False, *, base=None):
        try:
            target = urlsplit(value)
        except ValueError:
            self.error(source,"链接格式无法解析",line)
            return
        if target.scheme or target.netloc:
            if static and target.scheme != "data":
                self.error(source, "静态资源必须来自本地前端目录", line)
                return
            self.count["externalSkipped"] += 1
            return
        path = unquote(target.path)
        anchor = unquote(target.fragment)
        if "\0" in path or (static and "\\" in path):
            self.error(source, "链接包含无效的路径字符", line)
            return
        if path.startswith("/practice/model-ui/"):
            dest = FRONT / path[len("/practice/model-ui/"):]
        elif path.startswith("/"):
            if static and (not path.startswith("/api/") or Path(path).suffix in WEB_CODE):
                self.error(source,"静态资源不应依赖站点根路径 "+path,line)
            else:
                self.count["absoluteSkipped"] += 1
            return
        else:
            dest = (base or source.parent) / path if path else source
        if static and dest.is_dir():
            dest = dest/"index.html"
        self.count["staticReferences" if static else "markdownReferences"] += 1
        lexical = Path(os.path.abspath(dest))
        resolved = dest.resolve()
        allowed = FRONT if static else ROOT
        if not (lexical.is_relative_to(allowed) and resolved.is_relative_to(allowed)) and not (
                not static and lexical == resolved and resolved in REPO_FILES):
            self.error(source,"相对链接超出项目范围 "+value,line)
            return
        if not resolved.exists():
            self.error(source,"找不到引用 "+value,line)
            return
        if resolved.is_file():
            self.required.add(resolved)
            if static:
                self.references[source].add(resolved)
                if source.is_relative_to(FRONT/"shared") and resolved.is_relative_to(FRONT/"features"):
                    self.error(source, "共享资源不能依赖页面模块 "+value, line)
        if not anchor or not resolved.is_file():
            return
        if resolved.suffix in (".md",".html"):
            if resolved not in self.anchors:
                text = resolved.read_text()
                self.anchors[resolved] = headings(text) if resolved.suffix==".md" else set(
                    re.findall(r"""\b(?:name|id)=["']([^"']+)["']""",text))
            if anchor not in self.anchors[resolved]:
                self.error(source,"找不到目标锚点 "+value,line)
            self.count["anchors"] += 1
        elif match := LINE.fullmatch(anchor):
            begin, end = int(match[1]), int(match[2] or match[1])
            if not 1 <= begin <= end <= len(resolved.read_text().splitlines()):
                self.error(source,"行号超出目标范围 "+value,line)
            self.count["lineRanges"] += 1

    def markdown(self):
        for path in (*ROOT_DOCS, *files(ROOT)):
            if path.suffix.lower() != ".md" or not self.require(path):
                continue
            self.required.add(path)
            self.count["markdownFiles"] += 1
            fence = None
            for line, text in enumerate(path.read_text().splitlines(),1):
                mark = re.match(r'^\s{0,3}(`{3,}|~{3,})',text)
                if mark and (not fence or mark[1].startswith(fence)):
                    fence = None if fence else mark[1]
                    continue
                if fence:
                    continue
                text = re.sub(r'(`+)[^`]*?\1', '', text)
                for pattern in (INLINE, DEFINITION):
                    for match in pattern.finditer(text):
                        self.link(path,line,match[1] or match[2])
                for ref in re.findall(r"""<(?:a|img)\s[^>]*?(?:href|src)=["']([^"']+)["']""",text,re.I):
                    self.link(path,line,ref)

    def web_links(self, source, text, css, first_line=1):
        def check(match, base):
            line = first_line + text.count("\n", 0, match.start())
            self.link(source, line, match[1].strip("\"'") if css else match[1], True, base=base)

        if css:
            for match in CSS.finditer(text):
                check(match, source.parent)
            return

        # import("./x.js") 与 location.href="./x.html" 使用不同的相对路径基准。
        imports = set()
        for match in MODULE.finditer(text):
            imports.add(match.start(1))
            check(match, source.parent)
        for match in STATIC.finditer(text):
            if match.start(1) in imports:
                continue
            # pathname.endsWith("/team.html") 是后缀判断，不会加载站点根目录的页面。
            if match[1].startswith("/") and text[:match.start()].rstrip().endswith((".endsWith(", ".startsWith(")):
                continue
            check(match, FRONT)

    def web_entries(self):
        pages, assets = set(), set()
        feature_exports, shared_exports = set(), set()
        shared_reads = []
        for path in files(FRONT):
            self.required.add(path)
            self.count["frontendFiles"] += 1
            if path.is_symlink():
                self.error(path, "静态资源不得依赖软链接")
                continue
            if path.suffix not in WEB_CODE and path.suffix != ".html":
                continue
            text = path.read_text()
            if path.suffix in WEB_CODE:
                assets.add(path)
                if path.suffix in (".js", ".mjs"):
                    shared = path.is_relative_to(FRONT/"shared")
                    for line, code in enumerate(text.splitlines(), 1):
                        if code.lstrip().startswith(("//", "/*", "*")):
                            continue
                        for name, assign in GLOBAL.findall(code):
                            if assign:
                                (shared_exports if shared else feature_exports).add(name)
                            elif shared:
                                shared_reads.append((path, line, name))
                self.web_links(path, text, path.suffix == ".css")
                continue
            if path.parent != FRONT:
                self.error(path, "HTML 入口须保留在前端根目录")
            else:
                pages.add(path)
            parser = Markup(path, self)
            parser.feed(text)
            parser.close()

        for path, line, name in shared_reads:
            if name in feature_exports and name not in shared_exports:
                self.error(path, "共享脚本不能读取页面专用全局对象 "+name, line)
        if not pages:
            self.error(FRONT, "前端根目录缺少 HTML 入口")
        # 两个未被任何页面加载的脚本相互导入，不能算作入口覆盖。
        reached = set()
        pending = list(pages)
        while pending:
            path = pending.pop()
            if path in reached:
                continue
            reached.add(path)
            pending.extend(self.references.get(path, ()))
        self.count["htmlFiles"] = len(pages)
        self.count["reachableAssets"] = len(assets & reached)
        for path in sorted(assets - reached):
            if path.relative_to(FRONT) in STANDALONE:
                self.notes.append(relative(path) + " 是独立组件，不由工作台加载")
            else:
                self.error(path, "从 HTML 入口无法加载此脚本或样式")

    def web(self):
        self.web_entries()
        for filename, signatures in {
            "AEMOTION-LICENSE.txt": ("GNU GENERAL PUBLIC LICENSE","Version 3, 29 June 2007","END OF TERMS AND CONDITIONS"),
            "XYFLOW-LICENSE.txt": ("MIT License","webkid GmbH","Permission is hereby granted"),
            "NOTICE.txt": ("GPL-3.0-or-later","AEMOTION-LICENSE.txt","XYFLOW-LICENSE.txt","xyflow/xyflow"),
        }.items():
            path = FRONT/"wire-licenses"/filename
            if self.require(path):
                if not all(term in path.read_text() for term in signatures):
                    self.error(path,"授权文本或来源声明不完整")
                self.count["licenseFiles"] += 1
        for path in (BACK/"deploy/model.example.json",FRONT/"examples/orders/A1024.json"):
            if not self.require(path):
                continue
            try:
                sample = json.loads(path.read_text())
                if path.name=="model.example.json":
                    providers = sample["providers"]
                    configured = {p+"/"+m for p, data in providers.items() for m in data["models"]}
                    if not {"deepseek","openai"}.issubset(providers) or sample["default_model"] not in configured:
                        self.error(path,"示例提供商或默认模型不完整")
                    for data in providers.values():
                        if not (isinstance(data["models"],list) and data["models"]
                                and urlsplit(data["base_url"]).scheme in ("http","https")
                                and urlsplit(data["base_url"]).hostname and "proxy_url" in data):
                            self.error(path,"模型列表、服务地址或代理示例不完整")
                    if any(data.get("api_key") for data in providers.values()):
                        self.error(path,"示例中不得保存实际凭据")
                elif not (sample["orderId"]=="A1024" and sample["currency"] and sample["status"]
                          and isinstance(sample["lines"],list) and sample["lines"]):
                    self.error(path,"查单样例缺少可供画布使用的示例订单")
                self.count["jsonExamples"] += 1
            except (ValueError,KeyError,AttributeError,TypeError):
                self.error(path,"JSON 样例格式或字段不正确")

    def build(self):
        ignore = REPO/".dockerignore"
        if not ignore.is_file():
            return
        patterns = [s.strip() for s in ignore.read_text().splitlines() if s.strip() and not s.lstrip().startswith("#")]
        def included(path):
            keep = True
            for rule in patterns:
                token=rule.lstrip("!").strip("/")
                if token=="**" or path.relative_to(REPO).match(token):
                    keep=rule.startswith("!")
            return keep
        for conf in [ROOT/"compose.yaml",ROOT/"compose.external.yaml",ROOT/"deploy/application.yaml"]:
            if not conf.is_file():
                continue
            for n,line in enumerate(conf.read_text().splitlines(),1):
                if match:=re.search(r'\bfile:\s*([\w./-]+)',line):
                    self.require(conf.parent/match[1])
                if match:=re.search(r'^\s*-\s+(\.[./][^:\s]+):',line):
                    self.require(conf.parent/match[1])
                if match:=re.search(r'^\s*dockerfile:\s*(\S+)',line):
                    self.require(REPO/match[1])
                if match:=re.search(r'^\s*context:\s*(\S+)',line):
                    if (conf.parent/match[1]).resolve()!=REPO:
                        self.error(conf,"构建上下文应与统一仓库布局一致",n)
        dependencies=set(files(FRONT))
        for image in (ROOT/"deploy").glob("*.Dockerfile"):
            for n,line in enumerate(image.read_text().splitlines(),1):
                if not re.match(r'^(COPY|ADD)\s',line,re.I) or "--from=" in line:
                    continue
                for src in [v for v in shlex.split(line)[1:-1] if not v.startswith("--")]:
                    path=(REPO/src).resolve()
                    if not path.is_relative_to(ROOT) or not path.exists():
                        self.error(image,"本地构建输入不存在或不在 Helm 内 "+src,n)
                    elif path.is_file():
                        dependencies.add(path)
                    else:
                        dependencies.update(files(path))
        pom=BACK/"pom.xml"
        if pom.is_file():
            try:
                tree=ET.parse(pom)
                for resource in tree.findall(".//{*}build/{*}resources/{*}resource"):
                    folder=BACK/resource.findtext("{*}directory","")
                    for include in resource.findall("{*}includes/{*}include"):
                        paths=list(folder.glob(include.text))
                        if not paths:
                            self.error(pom,"Maven 资源模式没有匹配 "+relative(folder)+"/"+include.text)
                        dependencies.update(paths)
            except ET.ParseError:
                self.error(pom,"Maven 配置无法解析")
        for path in sorted(dependencies):
            if not included(path):
                self.error(path,"构建输入被 .dockerignore 排除")
            self.required.add(path)
        self.count["buildInputs"]=len(dependencies)

    def run(self,strict):
        self.layout()
        self.web()
        self.markdown()
        self.build()
        if self.head:
            listed=set(git(REPO,"ls-files","-z","--","helm",*(relative(p) for p in REPO_FILES)).split("\0"))
            missing=[relative(p) for p in sorted(self.required) if relative(p) not in listed]
            self.count["untrackedRequired"]=len(missing)
            if missing:
                message=f"{len(missing)} 个必要文件尚未进入 Git 索引。例如 "+", ".join(missing[:4])
                (self.errors if strict else self.notes).append(message)
        return {"ok":not self.errors,"head":self.head,"checks":dict(self.count),"errors":self.errors,"notes":self.notes}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json",action="store_true",help="只输出 JSON 摘要")
    parser.add_argument("--require-tracked",action="store_true",help="干净检出或提交前要求所有必要文件已加入 Git 索引")
    args=parser.parse_args()
    result=Audit().run(args.require_tracked)
    if args.json:
        print(json.dumps(result,ensure_ascii=False,indent=2))
    else:
        print("Helm 布局核验", "通过" if result["ok"] else "未通过",result["head"] or "无法定位提交")
        print(json.dumps(result["checks"],ensure_ascii=False))
        for key,title in (("errors","错误"),("notes","提示")):
            for item in result[key]:print(title,item)
    return 0 if result["ok"] else 1


if __name__=="__main__":
    sys.exit(main())

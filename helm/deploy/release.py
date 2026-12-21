"""核对本次发布的构建输入与镜像内文件。默认只读，不连接部署数据库。"""
import argparse
import re
import tarfile
import tempfile
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

DEPLOY = Path(__file__).resolve().parent
HELM = DEPLOY.parent
ROOT = HELM.parent
MANIFEST = DEPLOY / "release.json"
IMAGES = {
    "backend": "helm-agent-backend:dev", "frontend": "helm-agent-frontend:dev",
    "nginx": "nginx:stable-alpine", "mysql": "mysql:8.4",
    "python": "python:3.12.13-slim-bookworm", "python_build": "python:3.12.13-bookworm",
    "jre": "eclipse-temurin:21-jre-jammy", "maven": "maven:3.9-eclipse-temurin-21",
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs():
    ignore = ROOT / ".dockerignore"
    paths = {ignore, HELM/"compose.yaml", HELM/"compose.external.yaml"}
    for pattern in ignore.read_text().splitlines():
        if not pattern.startswith("!helm/"):
            continue
        matched = list(ROOT.glob(pattern[1:]))
        if not matched:
            raise ValueError("未找到构建文件 " + pattern)
        for file in matched:
            if not file.is_file() or file.is_symlink() or not file.resolve().is_relative_to(HELM):
                raise ValueError("不允许非项目文件 " + pattern)
            paths.add(file)
    for pattern in ("*.py", "*.sh", "*.conf", "*.yaml"):
        paths.update(DEPLOY.glob(pattern))
    return {p.relative_to(ROOT).as_posix(): digest(p) for p in sorted(paths)}


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, timeout=50).strip()


def inspect_image(name):
    row = json.loads(docker("image", "inspect", name))[0]
    return {"platform": row["Os"]+"/"+row["Architecture"], "id": row["Id"],
            "revision": (row["Config"].get("Labels") or {}).get("org.opencontainers.image.revision"),
            "references": sorted(row.get("RepoDigests") or [])}


def payload(image, paths):
    lines = docker("run", "--rm", "--read-only", "--network=none", "--cap-drop=ALL",
                   "--entrypoint", "sha256sum", image, *paths).splitlines()
    output = {}
    for line in lines:
        value, filename = line.split(maxsplit=1)
        output[filename] = value
    if set(output) != set(paths):
        raise ValueError("镜像内文件不完整")
    return output


def frontend_files(files):
    static = {path.removeprefix("helm/frontend/"): digest
              for path, digest in files.items() if path.startswith("helm/frontend/")}
    # 源码清单只列组件的当前地址，镜像和公共入口还要支持旧宿主使用的根地址。
    if "shared/model/model-ui.js" in static:
        current = static["shared/model/model-ui.js"]
        if static.setdefault("model-ui.js", current) != current:
            raise ValueError("嵌入组件的两个入口在清单中有冲突")
    return static


def frontend_payload(files):
    return {"/usr/share/nginx/html/" + path: digest for path, digest in frontend_files(files).items()}


def verify(expected, actual, message):
    delta = sorted(key for key in set(expected)|set(actual) if expected.get(key)!=actual.get(key))
    if delta:
        raise ValueError(message+"、".join(delta[:12]))


def git(*args):
    return subprocess.check_output(["git",*args],cwd=ROOT,text=True).strip()


def source_commit(files, revision=None):
    head=git("rev-parse","--verify","HEAD")
    revision=revision or head
    if not re.fullmatch("[0-9a-f]{40,64}",revision):
        raise ValueError("清单缺少可复核的 Git 提交")
    # 仅绑定实际部署目录和构建输入，本地镜像清单随构建生成。
    subprocess.run(["git","merge-base","--is-ancestor",revision,head],cwd=ROOT,check=True)
    if git("status","--porcelain","--untracked-files=all","--","helm",".dockerignore",":(exclude)helm/deploy/release.json"):
        raise ValueError("Helm 含未提交的变更，请先核对并提交项目文件")
    subprocess.run([sys.executable,"-B",str(DEPLOY/"check-layout.py"),"--require-tracked"],cwd=HELM,check=True)
    if git("diff","--name-only",revision,head,"--",*files):
        raise ValueError("当前构建文件与清单所指 Git 提交不一致")
    # 同时阻止被忽略的新文件、索引标记为跳过检查的工作树内容混入镜像。
    pinned=git("ls-tree","-r",revision,"--",*files).splitlines()
    wanted={item.split("\t",1)[1]:item.split()[2] for item in pinned if item.startswith("100")}
    if set(wanted)!=set(files):
        raise ValueError("存在未由目标提交包含的文件")
    hashes=git("hash-object","--no-filters","--",*files).splitlines()
    verify(wanted,dict(zip(files,hashes)),"本地构建输入不属于目标提交 ")
    return revision


def build(names, commit):
    """从单个 Git 提交导出干净上下文，绝不从运行目录或当前 target 打包。"""
    with tempfile.TemporaryDirectory(prefix="helm-build-") as tmp:
        context=Path(tmp)
        archive=context/"source.tar"
        subprocess.run(["git","archive","--output",str(archive),commit,".dockerignore","helm"],cwd=ROOT,check=True)
        with tarfile.open(archive) as packaged:
            packaged.extractall(context,filter="data")
        archive.unlink()
        for service,base in (("backend",["maven","jre","python","python_build"]),("frontend",["nginx"])):
            args=["docker","build","--iidfile",str(context/(service+".id")),"--build-arg","HELM_REVISION="+commit]
            for key in base:
                args.extend(["--build-arg",key.upper()+"_IMAGE="+names[key]])
            args.extend(["--file","helm/deploy/"+service+".Dockerfile","."])
            subprocess.run(args,cwd=context,check=True)
            image=(context/(service+".id")).read_text().strip()
            if not re.fullmatch("sha256:[a-f0-9]{64}",image):
                raise ValueError("构建未返回镜像摘要")
            tag="helm-agent-"+service+":build-"+image[7:19]
            if docker("image","ls","--quiet","--no-trunc",tag) not in ("",image):
                raise ValueError("镜像标签已指向不同构建，保留原标签")
            docker("tag",image,tag)
            names[service]=tag
            print(service,tag)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--sources",action="store_true",help="首次构建前核对 Git 输入，无需本地清单或 Docker")
    ap.add_argument("--record",action="store_true",help="从已标记 Git 提交的本地镜像重建清单")
    ap.add_argument("--images",action="store_true",help="同时核对镜像载荷")
    ap.add_argument("--strict",action="store_true",help="严格核对 Git 提交和镜像摘要，发布前使用")
    ap.add_argument("--build",action="store_true",help="从无变更的 Helm 提交构建前后端并生成发布清单")
    args=ap.parse_args()
    record=args.record or args.build
    files=inputs()
    if args.sources:
        if record or args.images or args.strict:
            ap.error("--sources 仅用于单独核对构建输入")
        revision=source_commit(files)
        print("已核对源码提交",revision,"及构建输入",len(files),"项")
        return
    if not record and not MANIFEST.is_file():
        raise ValueError("没有本地发布清单。请先按部署手册准备基础镜像，再运行 python3 -B deploy/release.py --build")
    expected={} if record else json.loads(MANIFEST.read_text())
    if not record:
        verify(expected["inputs"],files,"与记录的源码不同，涉及 ")
    revision=None
    if record or args.strict:
        revision=source_commit(files,None if record else expected.get("sourceCommit",""))
        if not record and revision!=expected.get("sourceCommit"):
            raise ValueError("该清单没有记录构建提交")
    print("已核对构建与部署文件",len(files))
    if not (args.images or record or args.strict):
        return
    names={k:os.environ.get("HELM_"+k.upper()+"_IMAGE",expected.get("tags",{}).get(k,fallback))
           for k,fallback in IMAGES.items()}
    if not record and not args.strict:
        # 新装的 compose build 使用本地缺省标签，交付实例优先使用随清单固定的标签。
        for role in ("frontend","backend"):
            if "HELM_"+role.upper()+"_IMAGE" not in os.environ and not docker("image","ls","-q",names[role]):
                names[role]=IMAGES[role]
    if args.build:
        build(names,revision)
    static=frontend_payload(files)
    verify(static,payload(names["frontend"],list(static)),"前端镜像不符 ")
    backend=payload(names["backend"],["/app/model-ui-service.jar","/app/runtime-entry.py",
                      "/opt/knowledge/model/model.onnx","/opt/knowledge/model/tokenizer.json",
                      "/opt/knowledge/encode.py"])
    for key,source in [("/app/runtime-entry.py","helm/deploy/runtime-entry.py"),
                       ("/opt/knowledge/encode.py","helm/backend/src/knowledge/encode.py")]:
        if backend[key]!=files[source]:
            raise ValueError("后端镜像不符 "+key)
    images={key:inspect_image(names[key]) for key in (names if record else ("frontend","backend"))}
    if revision:
        for k in ("frontend","backend"):
            if images[k].get("revision")!=revision:
                raise ValueError("镜像未由目标 Git 提交生成 "+k)
    if record:
        if inputs()!=files or git("rev-parse","HEAD")!=revision:
            raise ValueError("构建过程中源码发生变化，保留上次清单")
        manifest={"schema":"015-handoff","sourceCommit":revision,"tags":{k:names[k] for k in ("frontend","backend")},
                  "images":images,"payload":backend,"inputs":files}
        with tempfile.NamedTemporaryFile("w",dir=DEPLOY,delete=False) as out:
            out.write(json.dumps(manifest,ensure_ascii=False,indent=2,sort_keys=True)+"\n")
        os.replace(out.name,MANIFEST)
    else:
        verify(expected["payload"],backend,"后端镜像文件变更 ")
        for k,details in images.items():
            if details["id"]!=expected["images"][k]["id"]:
                if args.strict:
                    raise ValueError(k+" 镜像 ID 与验收镜像不符")
                print(k,"本地重建的镜像 ID 与验收镜像不同，请单独核对基础镜像与运行时。")
    print("已核对静态文件",len(static),"项，后端包、入口、模型和编码器",len(backend),"项。")


if __name__=="__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as err:
        sys.exit(str(err))

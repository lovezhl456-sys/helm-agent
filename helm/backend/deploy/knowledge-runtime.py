"""准备本机语义模型；--install 复制已验证的运行环境到正式服务目录。"""
import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "target/knowledge-runtime"
REV = "75c43b069aac4d136ba6bc1122f995fedcfd2781"
FILES = {
    "onnx/model_quantized.onnx": ("model.onnx", "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc"),
    "tokenizer.json": ("tokenizer.json", "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26"),
}


def prepare(args):
    (BUILD / "model").mkdir(parents=True, exist_ok=True)
    py = BUILD / "python/bin/python"
    if not py.exists():
        subprocess.run([args.python, "-m", "venv", str(BUILD / "python")], check=True)
    subprocess.run([str(py), "-m", "pip", "install", "onnxruntime==1.22.1", "tokenizers==0.21.4", "numpy==2.2.6"], check=True)
    for remote, (name, digest) in FILES.items():
        target = BUILD / "model" / name
        if not target.exists() or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            url = args.hub.rstrip("/") + "/Xenova/bge-small-zh-v1.5/resolve/" + REV + "/" + remote
            with urllib.request.urlopen(url, timeout=120) as r:
                data = r.read(32 * 1024 * 1024)
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("模型文件摘要不符 " + name)
            target.write_bytes(data)
    shutil.copyfile(ROOT / "src/knowledge/encode.py", BUILD / "encode.py")


def install():
    base = Path.home() / "Library/Application Support/ModelUI"
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    for _, (name, digest) in FILES.items():
        if hashlib.sha256((BUILD / "model" / name).read_bytes()).hexdigest() != digest:
            raise ValueError("请先准备并验证本地模型 " + name)
    version = "bge-zh-" + REV[:12] + "-" + hashlib.sha256((ROOT / "src/knowledge/encode.py").read_bytes()).hexdigest()[:12]
    releases = base / "knowledge-releases"
    releases.mkdir(mode=0o700, exist_ok=True)
    dest = releases / version
    with tempfile.TemporaryDirectory(dir=releases) as work:
        if not dest.exists():
            stage = Path(work) / "release"
            stage.mkdir(mode=0o700)
            # 同一权重修订的解释器和模型可从已有私有发行目录复用，目录切换只替换编码程序。
            previous = base / "knowledge-runtime"
            same_release = previous.is_symlink() and previous.resolve().parent == releases and previous.resolve().name.startswith("bge-zh-" + REV[:12] + "-")
            for name in ("python", "model"):
                source = previous / name if same_release else BUILD / name
                shutil.copytree(source, stage / name, symlinks=True,
                                copy_function=os.link if same_release else shutil.copy2,
                                ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copyfile(ROOT / "src/knowledge/encode.py", stage / "encode.py")
            subprocess.run([str(stage / "python/bin/python"), "-I", str(stage / "encode.py")], input=b'["test"]', stdout=subprocess.DEVNULL, check=True)
            os.rename(stage, dest)
        pointer = Path(work) / "current"
        pointer.symlink_to(dest)
        os.replace(pointer, base / "knowledge-runtime")
    print("知识检索本地运行环境已就绪", dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", action="store_true")
    parser.add_argument("--python", default=sys.executable, help="Python 3.12 可执行文件")
    parser.add_argument("--hub", default="https://huggingface.co")
    args = parser.parse_args()
    install() if args.install else prepare(args)

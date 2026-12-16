"""构建时校验离线权重。仅接受已锁定的版本与两个来源文件。"""
import hashlib
from pathlib import Path
import urllib.request

REV = "75c43b069aac4d136ba6bc1122f995fedcfd2781"
FILES = {
    "onnx/model_quantized.onnx": ("model.onnx", "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc"),
    "tokenizer.json": ("tokenizer.json", "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26"),
}
target = Path("/opt/knowledge/model")
target.mkdir(exist_ok=True)
for source, (name, expected) in FILES.items():
    data = target / name
    if not data.exists():
        url = f"https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/{REV}/{source}"
        with urllib.request.urlopen(url, timeout=180) as sock:
            data.write_bytes(sock.read(32 * 1024 * 1024))
    if hashlib.sha256(data.read_bytes()).hexdigest() != expected:
        raise RuntimeError("知识模型校验失败 " + name)

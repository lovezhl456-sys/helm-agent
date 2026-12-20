"""使用受控临时运行库和已校验的本地 BGE 资源。"""
import shutil

from tests.paths import BACKEND
from tests.support.quality.quality_support import Lab


def service():
    base = BACKEND / "target/knowledge-runtime"
    for filename in ("model/model.onnx", "model/tokenizer.json", "python/bin/python"):
        if not (base / filename).is_file():
            raise RuntimeError(f"需要真实 BGE 运行时 {base / filename}")

    lab = Lab(seed=False)
    # 模型与 Python 依赖只读复用，当前编码脚本只写入临时实例。
    runtime = lab.rt.dir / "phase1-encoder"
    runtime.mkdir()
    for name in ("python", "model"):
        (runtime / name).symlink_to(base / name, target_is_directory=True)
    shutil.copyfile(BACKEND / "src/knowledge/encode.py", runtime / "encode.py")
    lab.rt.extra_env["MODEL_UI_KNOWLEDGE_RUNTIME"] = str(runtime)
    return lab

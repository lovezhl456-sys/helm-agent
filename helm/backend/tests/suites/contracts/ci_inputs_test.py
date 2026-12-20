"""CI 反例只使用现场拼接的无效文本，避免把命中值写入版本库或日志。"""
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.paths import BACKEND
from tests.support.scripts import load_script

ci_inputs = load_script(BACKEND / "deploy/ci_inputs.py")


def main():
    for path in ("helm/local/team", "helm/.env.production", "helm/a/model.json", "helm/t/x.db-wal",
                 "helm/target/x", "helm/a/client.pem", "helm/x.sqlite3", "helm/test/node_modules/lib.js"):
        assert list(ci_inputs.findings(path, b"sample")), path
    for path in ("helm/.env.example","helm/backend/deploy/model.example.json",
                 "helm/backend/src/main/java/local/modelui/persistence/Db.java"):
        assert not list(ci_inputs.findings(path, b"sample")), path
    text = b"ghp_" + b"z"*30
    for pattern in [text, b"-----BEGIN " + b"PRIVATE KEY-----", b"https://" + b"user:invalid@loopback"]:
        assert list(ci_inputs.findings("helm/code",pattern))
    with TemporaryDirectory() as temp:
        root = Path(temp)
        subprocess.run(["git","init","-q"],cwd=root,check=True)
        script = root/"helm/backend/deploy/ci_inputs.py"
        script.parent.mkdir(parents=True)
        script.write_bytes(Path(ci_inputs.__file__).read_bytes())
        doc = root/"helm/fixture.md"
        doc.write_bytes(text)
        subprocess.run(["git","add","--","helm"],cwd=root,check=True)
        doc.write_text("已在编辑器更改，但索引仍是错误样本。")
        cmd = [sys.executable,"-B",str(script)]
        result = subprocess.run(cmd,cwd=root,capture_output=True)
        assert result.returncode and b"fixture.md" in result.stdout and text not in result.stdout+result.stderr
        subprocess.run(["git","add","--","helm/fixture.md"],cwd=root,check=True)
        subprocess.run(cmd,cwd=root,check=True)
    print("Git 输入路径、暂存差异、错误与日志保护检查通过")


if __name__=="__main__":
    main()

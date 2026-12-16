"""旧库停写、封存和回退。只访问操作人显式指定的旧目录，不代替操作人开通新写入。"""
import argparse
import fcntl
import os
from pathlib import Path
import subprocess
import sys

BASE = Path(__file__).resolve().parents[1]


def run(action, legacy, external=False, review=None):
    legacy = legacy.resolve(strict=True)
    private = Path(os.getenv("HELM_PRIVATE_DIR", BASE/"local")).resolve(strict=True)
    if private.stat().st_mode & 0o077:
        raise ValueError("私有目录仅可由当前用户访问。")
    lock = legacy/"service.lock"
    for item in (lock,legacy/"workflows.sqlite3"):
        if not item.is_file() or item.is_symlink():
            raise ValueError("缺少可靠的源服务运行文件。")
    if lock.read_text()!="helm-handoff-v1":
        raise ValueError("旧服务未声明支持停写。请先在原库上运行本版 SQLite 兼容服务，并停用更早的启动器。")
    if action!="drain-source":
        if not (legacy/".helm-maintenance").is_file():
            raise ValueError("源端尚未停写。")
        # Desktop 文件共享与原生 Linux 文件锁实现可能不同，先在源端宿主检查。
        with lock.open("r+") as fp:
            try:
                fcntl.flock(fp,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("源端仍在执行，请先等待在途操作结束并停止旧进程。") from None
    command=["docker","compose"]
    if external:
        command+=["-f","compose.external.yaml"]
    command+=["run","--rm","--user",f"{os.getuid()}:{os.getgid()}",
             "-e","MODEL_UI_DB_JOB="+action,"-e","MODEL_UI_LEGACY_DIR=/source",
             "-v",str(legacy)+":/source:rw"]
    if action=="freeze-source":
        command+=["-v",str(private/"input")+":/frozen:rw","-e","MODEL_UI_SQLITE_SNAPSHOT=/frozen/source.sqlite"]
    if review is not None:
        if action!="restore-source":
            raise ValueError("外部回执核对文件只在回退时使用。")
        path=review.resolve(strict=True)
        if not path.is_file() or path.stat().st_mode & 0o077:
            raise ValueError("核对文件必须为私有普通文件。")
        command+=["-v",str(path)+":/run/review.json:ro","-e","MODEL_UI_RECOVERY_CLEARANCE=/run/review.json"]
    subprocess.run([*command,"migrate"],cwd=BASE,check=True)
    if action=="freeze-source":
        # 文件位于 0700 私有根内部，仅作为只读快照交给迁移容器的不同 UID。
        (private/"input/source.sqlite").chmod(0o444)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["drain-source","freeze-source","restore-source"])
    parser.add_argument("--legacy-dir",required=True,type=Path)
    parser.add_argument("--external",action="store_true")
    parser.add_argument("--clearance",type=Path)
    args=parser.parse_args()
    try:
        run(args.action,args.legacy_dir,args.external,args.clearance)
    except (OSError,ValueError,subprocess.CalledProcessError) as err:
        sys.exit(str(err))

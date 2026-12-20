"""只验收已构建的镜像。用临时 Compose 项目核对四服务与重建，不发布镜像。"""
from pathlib import Path
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
HELM = ROOT.parent
spec = spec_from_file_location("helm_release", HELM / "deploy/release.py")
release = module_from_spec(spec)
spec.loader.exec_module(release)


def main():
    if not __debug__ or os.getenv("PYTHONOPTIMIZE"):
        raise SystemExit("必须启用 Python 断言")
    images={key:os.environ["HELM_"+key.upper()+"_IMAGE"] for key in ("backend","frontend","mysql","nginx")}
    revision=os.environ["HELM_REVISION"]
    if not revision or not all(images.values()):
        raise SystemExit("请指定本次构建的版本标识和四个独立镜像")
    meta={kind:release.inspect_image(name) for kind,name in images.items()}
    for kind in ("backend","frontend"):
        if meta[kind]["revision"]!=revision:
            raise SystemExit(kind+" 镜像标签与测试版本不一致")
    files=release.inputs()
    static={"/usr/share/nginx/html/"+key.removeprefix("helm/frontend/"):value
            for key,value in files.items() if key.startswith("helm/frontend/")}
    release.verify(static,release.payload(images["frontend"],list(static)),"静态资源不一致 ")
    result=release.payload(images["backend"],["/app/model-ui-service.jar","/app/runtime-entry.py","/opt/knowledge/encode.py"])
    for path,source in [("/app/runtime-entry.py","helm/deploy/runtime-entry.py"),
                        ("/opt/knowledge/encode.py","helm/backend/src/knowledge/encode.py")]:
        if result[path]!=files[source]:
            raise SystemExit(path+" 与当前源码不一致")
    report={"revision":revision,"staticFiles":len(static),"jar":result["/app/model-ui-service.jar"],
            "images":{name:entry["id"] for name,entry in meta.items()},"checks":[]}
    env={k:v for k,v in os.environ.items() if not k.startswith(("MODEL_UI_","COMPOSE_","HELM_"))}
    env.update({"HELM_"+kind.upper()+"_IMAGE":name for kind,name in images.items()})
    env.update(HELM_REVISION=revision,PYTHONDONTWRITEBYTECODE="1",COMPOSE_DISABLE_ENV_FILE="1")
    for name,script in (("runtime",["../deploy/runtime-acceptance.py",images["backend"]]),
                        ("compose",["-m","tests.suites.mysql.mysql_compose"])):
        start=time.monotonic()
        task=subprocess.run([sys.executable,"-Bu",*script],cwd=ROOT,env=env)
        report["checks"].append(dict(name=name,passed=task.returncode==0,seconds=round(time.monotonic()-start,2)))
        (ROOT/"target/ci-images-result.json").write_text(json.dumps(report,indent=2)+"\n")
        task.check_returncode()
    print("已核对容器运行时、静态文件、数据库接管与重建。")


if __name__=="__main__":
    main()

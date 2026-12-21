"""已有本机 Compose + MySQL 的应用升级入口。默认只读预检，绝不迁表、切库或改变流量。"""
import argparse
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote

import release

BASE=release.HELM
ROLES=("backend","frontend")
COUNTS={
    "runs":"runs WHERE terminal_ms IS NULL",
    "approval":"approvals WHERE status='pending'",
    "model":"model_calls WHERE status='dispatching'",
    "tools":"quality_calls WHERE state='dispatching'",
    "archive":"quality_jobs WHERE state IN ('ready','leased')",
    "inspection":"quality_inspections WHERE state IN ('queued','checking')",
    "repair":"quality_repairs WHERE state IN ('queued','attributing','building')",
    "replay":"quality_batches WHERE state IN ('queued','running')",
    "release":"quality_approvals WHERE state IN ('pending','applying')",
}


def require(condition,msg):
    if not condition:
        raise ValueError(msg)


def command(*args,env=None,body=None,timeout=150):
    # 不回显 Compose 合并配置和数据库命令，错误只包含动作名称与退出码。
    proc=subprocess.run(args,cwd=BASE,env=env,text=True,input=body,capture_output=True,timeout=timeout)
    if proc.returncode:
        raise RuntimeError(" ".join(args[:3])+" 失败，退出码 "+str(proc.returncode))
    return proc.stdout.strip()


def compose(*args,**kwargs):
    return command("docker","compose",*args,**kwargs)


def inspect(service):
    cid=compose("ps","--all","--quiet",service)
    require(re.fullmatch("[a-f0-9]{12,64}",cid),"未找到唯一的 "+service+" 容器")
    row=json.loads(command("docker","inspect",cid))[0]
    require(row["Config"]["Labels"]["com.docker.compose.project"]==os.environ["COMPOSE_PROJECT_NAME"],"容器不属于目标项目")
    return row


def before_stop():
    table=inspect("mysql")
    current=table["Config"]["Labels"]["com.docker.compose.config-hash"]
    require(compose("config","--hash","mysql").split()[-1]==current,"数据库配置已变更，禁止通过应用升级重建数据库")
    require(table["State"]["Health"]["Status"]=="healthy","数据库未就绪")
    return table["Id"]


def sql(select):
    return compose("exec","-T","mysql","sh","-c",
                   'MYSQL_PWD="$(cat /run/secrets/schema)" mysql -h127.0.0.1 -uhelm_schema -NB helm',
                   body="START TRANSACTION READ ONLY;\n"+select+";\nCOMMIT;\n")


def queues():
    query="SELECT "+",".join("(SELECT COUNT(*) FROM "+stage+")" for stage in COUNTS.values())
    values=list(map(int,sql(query).split()))
    require(len(values)==len(COUNTS),"队列快照不完整")
    print("队列",dict(zip(COUNTS,values)),flush=True)
    require(not any(values),"存在在途任务或审批，已停止切换")


def unlocked():
    for _ in range(20):
        state=sql("SELECT IS_FREE_LOCK(CONCAT('helm:',LEFT(SHA2(DATABASE(),256),48))) FROM helm_write_authority WHERE singleton_id=1 AND write_mode='serving'")
        if state=="1":
            return
        time.sleep(.5)
    raise ValueError("原写入锁仍被占用或数据库处于维护状态")


def get(port,path):
    conn=http.client.HTTPConnection("127.0.0.1",port,timeout=10)
    try:
        conn.request("GET",path,headers={"Cache-Control":"no-cache"})
        resp=conn.getresponse()
        require(resp.status==200,"端口 "+str(port)+" 读取失败 "+str(resp.status)+" "+path)
        return resp.read()
    finally:
        conn.close()


def ready(ports):
    for port in ports:
        try:
            command(sys.executable,"-B","deploy/wait-ready.py","--port",str(port),"--role","serving","--timeout","75")
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            raise ValueError(f"入口端口 {port} 未就绪") from exc


def verify_port(port,manifest):
    files = release.frontend_files(manifest["inputs"])
    require(files, "缺少前端清单")
    for path, expected in files.items():
        url = "/practice/model-ui/" + quote(path)
        require(hashlib.sha256(get(port, url)).hexdigest() == expected, "静态资源与清单不同 " + path)
    print("端口", port, "已核对静态资源", len(files), flush=True)


def check_images(manifest,database):
    require(inspect("mysql")["Id"]==database,"数据库实例发生变化")
    for service in (*ROLES,"nginx","mysql","migrate"):
        row=inspect(service)
        if service=="migrate":
            require(row["State"]["Status"]=="exited" and row["State"]["ExitCode"]==0,"数据库检查未正常完成")
        else:
            require(row["State"]["Health"]["Status"]=="healthy",service+" 未通过健康检查")
        key="backend" if service=="migrate" else service
        require(row["Image"]==manifest["images"][key]["id"],service+" 正在使用其他镜像")


def atomic(path,data):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as temp:
        temp.write(data)
        temp.flush()
        os.fsync(temp.fileno())
    os.replace(temp.name,path)


def preserve(port,experiment,bps):
    if not experiment:
        return {}
    detail=json.loads(get(port,"/api/model-ui/v1/quality/experiments/"+experiment))
    require(isinstance(detail, dict) and detail.get("id") == experiment, "返回的实验编号与预期不一致")
    require(detail["status"]=="active" and detail["activeBps"]==bps,"指定实验比例或状态与预期不一致")
    return {k:detail[k] for k in ("id","agentId","status","activeBps","currentStageId","routingMode","epoch",
                "baselineReleaseId","candidateReleaseId","policyRevision","revision","sourceRevision")}


def verify_entries(ports, manifest, options, stage, frozen=None):
    """预检建立所有入口一致的实验快照，切换和恢复后逐口对照原快照。"""
    for port in ports:
        try:
            verify_port(port, manifest)
            snapshot = preserve(port, options.experiment, options.bps)
            if frozen is None:
                frozen = snapshot
            require(snapshot == frozen, "实验版本或分流配置与首个入口的预检结果不一致")
        except (KeyError, ValueError, OSError, http.client.HTTPException) as exc:
            raise ValueError(f"{stage}端口 {port} 核对失败，{exc}") from exc
    return frozen


def switch(private,options):
    manifest=release.MANIFEST.read_bytes()
    target=json.loads(manifest)
    old=(private/"release.json").read_bytes()
    previous=json.loads(old)
    profile=private/"env"
    original=profile.read_bytes()
    new=original.decode()
    env=os.environ.copy()
    for role in ROLES:
        key="HELM_"+role.upper()+"_IMAGE"
        tag=target["tags"][role]
        require(re.fullmatch(r"[\w./-]+:[a-zA-Z0-9._-]+",tag),"镜像标签格式不正确")
        require(release.inspect_image(env[key])["id"]==previous["images"][role]["id"],"原镜像已被重新标记，无法安全恢复")
        new,n=re.subn("^export "+key+"="+re.escape(env[key])+"$","export "+key+"="+tag,new,flags=re.M)
        require(n==1,"私有配置与当前已加载镜像不符 "+key)
        env[key]=tag
    for role in ("nginx","mysql"):
        require(previous["images"][role]["id"]==target["images"][role]["id"],"网关或数据库镜像变更需另行升级")
    command(sys.executable,"-B","deploy/release.py","--strict",env=env)
    database=before_stop()
    check_images(previous,database)
    port=int(env["HELM_PORT"])
    ports = [port]
    if options.entry_port is not None and options.entry_port != port:
        ports.append(options.entry_port)
    require(all(1 <= value <= 65535 for value in ports), "入口端口须为 1 到 65535")
    ready(ports)
    frozen = verify_entries(ports, previous, options, "预检")
    queues()
    rev=target["sourceCommit"]
    print("已核对原应用、数据库、入口与目标提交",rev,flush=True)
    if not options.apply:
        print("仅预检，未变更服务")
        return
    require(options.apply==rev,"批准的提交与验收版本不一致")
    require(manifest==release.MANIFEST.read_bytes() and original==profile.read_bytes() and old==(private/"release.json").read_bytes(),
            "预检过程中配置发生变化")
    if all(target["images"][k]["id"]==previous["images"][k]["id"] for k in ROLES):
        print("已使用该版本，保持运行")
        return
    start=time.monotonic()
    try:
        compose("stop","-t","35","backend")
        unlocked()
        queues()
        compose("up","--no-build","-d",env=env)
        ready(ports)
        ready_ms=round((time.monotonic()-start)*1000)
        for _ in range(25):
            if inspect("backend")["State"]["Health"]["Status"]=="healthy":
                break
            time.sleep(1)
        check_images(target,database)
        verify_entries(ports, target, options, "切换后", frozen)
        require(original==profile.read_bytes() and old==(private/"release.json").read_bytes(),"发布记录被并行修改")
        atomic(private/"release.json",manifest)
        try:
            atomic(profile,new.encode())
        except BaseException:
            atomic(private/"release.json",old)
            raise
    except BaseException:
        # 不触碰数据库和凭据。只恢复本次应用配置，保留期间新增的提交。
        print("切换未通过，正在恢复原应用镜像",file=sys.stderr,flush=True)
        compose("stop","-t","35","backend")
        unlocked()
        compose("up","--no-build","-d")
        ready(ports)
        verify_entries(ports, previous, options, "恢复后", frozen)
        print("旧应用入口已恢复",file=sys.stderr)
        raise
    print(json.dumps(dict(commit=rev,images=target["tags"],readyMs=ready_ms,
                          mysqlUnchanged=True,activeBps=frozen.get("activeBps"))))


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply",metavar="COMMIT",help="明确填写已验收的完整源码提交以切换")
    ap.add_argument("--entry-port",type=int,help="额外的本机入口端口")
    ap.add_argument("--experiment",help="保持此实验的生效版本和比例")
    ap.add_argument("--bps",type=int,help="预期比例，单位为万分之一")
    options=ap.parse_args()
    if options.experiment is not None or options.bps is not None:
        require(re.fullmatch("[a-f0-9-]{36}",options.experiment or "") and options.bps is not None and 0<=options.bps<=10000,
                "实验编号和预期比例需同时提供")
    require(os.environ["HELM_DB_ROLE"]=="serving" and os.environ["COMPOSE_PROJECT_NAME"],"须先加载本机服务配置")
    private=Path(os.environ["HELM_PRIVATE_DIR"]).resolve()
    # 目录锁不随两个文件的原子替换丢失，预检不创建锁文件。
    handle=os.open(private,os.O_RDONLY)
    try:
        try:
            fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("另一个发布任务占用同一工作区") from exc
        switch(private,options)
    finally:
        os.close(handle)


if __name__=="__main__":
    try:
        main()
    except (KeyError,ValueError,RuntimeError,OSError,subprocess.SubprocessError) as exc:
        sys.exit(str(exc))

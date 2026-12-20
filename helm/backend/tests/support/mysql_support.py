"""仅创建自己持有的临时 MySQL 数据库，不接受外部 DSN。退出时只关闭本进程创建的容器。"""
import atexit
import contextlib
import json
import os
from pathlib import Path
import re
import shutil
import secrets
import subprocess
import tempfile
import time
import zipfile
from tests.support.runtime_support import ROOT, Runtime

_server = None
_databases = set()


def docker(*cmd, body=b"", check=True):
    return subprocess.run(["docker", *cmd], input=body, capture_output=True, check=check)


def ensure_database_server():
    global _server
    if _server:
        return _server
    password = secrets.token_hex(32)
    with tempfile.TemporaryDirectory() as tmp:
        envfile = Path(tmp)/"synthetic.env"
        envfile.write_text("MYSQL_ROOT_PASSWORD="+secrets.token_hex(32)+"\nMYSQL_USER=helm_test\nMYSQL_PASSWORD="+password+"\nMYSQL_DATABASE=empty\n")
        envfile.chmod(0o600)
        cid = docker("run","--rm","-d","--label","helm.test=mysql-contract",
                     "--tmpfs","/var/lib/mysql:rw,size=2g","--env-file",str(envfile),
                     "-p","127.0.0.1::3306",os.getenv("HELM_TEST_MYSQL_IMAGE","mysql:8.4"),
                     "--mysqlx=OFF","--skip-log-bin","--innodb-buffer-pool-size=192M").stdout.decode().strip()
    assert re.fullmatch("[0-9a-f]{64}",cid)
    atexit.register(docker,"stop","-t","10",cid,check=False)
    port=int(docker("port",cid,"3306").stdout.decode().strip().split(":")[-1])
    for _ in range(90):
        result=docker("exec",cid,"sh","-c",'MYSQL_PWD="$MYSQL_PASSWORD" mysql -h127.0.0.1 -uhelm_test -N -e "select version()"',check=False)
        if result.returncode==0:
            assert result.stdout.startswith(b"8.4.")
            _server=cid,port,password
            return _server
        time.sleep(1)
    raise AssertionError("隔离 MySQL 未按时就绪。")


def dbsql(sql, db=""):
    cid,_,_=ensure_database_server()
    if db and db not in _databases:
        raise ValueError("只允许访问本进程创建的隔离库。")
    result=docker("exec","-i",cid,"sh","-c",
                  'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot --default-character-set=utf8mb4 -NB -r '+db,
                  body=sql.encode(),check=False)
    if result.returncode:
        code=re.search(rb"ERROR (\d+)",result.stderr)
        raise RuntimeError("MySQL 测试 SQL 失败 "+(code[1].decode() if code else ""))
    return result.stdout.decode()


def config(path, generation=None):
    _,port,password=ensure_database_server()
    database="qa_"+secrets.token_hex(8)
    _databases.add(database)
    dbsql(f"CREATE DATABASE {database} CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin; GRANT ALL ON {database}.* TO 'helm_test'@'%';")
    path.write_text(json.dumps(dict(database=database,host="127.0.0.1",user="helm_test",port=port,password=password,
                                    sslMode="DISABLED",generation=generation or "qa-"+secrets.token_hex(12))))
    path.chmod(0o600)
    key=path.parent/"vault.key"
    if not key.exists():
        key.write_text(secrets.token_hex(32))
        key.chmod(0o600)
    return database


def service_snapshot(directory):
    # Maven 并行构建会重写 target 中的包。迁移和验收进程必须使用同一个已完成的包。
    target=directory/"acceptance-service.jar"
    if target.exists():return target
    source=ROOT/"target/model-ui-service.jar"
    for attempt in range(5):
        try:
            with tempfile.NamedTemporaryFile(dir=directory,prefix="mysql-job-") as tmp:
                with source.open("rb") as content:shutil.copyfileobj(content,tmp)
                tmp.flush()
                with zipfile.ZipFile(tmp.name) as package:
                    if package.testzip() is not None:raise zipfile.BadZipFile("校验和不匹配")
                try:os.link(tmp.name,target)
                except FileExistsError:pass
                return target
        except (FileNotFoundError,zipfile.BadZipFile):
            if attempt==4:raise
            time.sleep(.4)


def job(cfg, mode, source=None, expect=None, **flags):
    env={k:v for k,v in os.environ.items() if not k.startswith("MODEL_UI_")}
    env.update(MODEL_UI_MYSQL_CONFIG=str(cfg),MODEL_UI_DATA_DIR=str(cfg.parent),
               MODEL_UI_DB_JOB=mode,MODEL_UI_VAULT_KEY_FILE=str(cfg.parent/"vault.key"),
               MODEL_UI_ACCEPTANCE_PROBES="1")
    if source:
        env.update(MODEL_UI_SQLITE_SNAPSHOT=str(source))
    env.update(flags)
    java=os.getenv("MODEL_UI_JAVA") or ROOT/"target/java-toolchain/jdk/bin/java"
    result=subprocess.run([str(java) if Path(java).is_file() else "java","-Xmx384m","-XX:ActiveProcessorCount=3",
                           "-jar",str(service_snapshot(cfg.parent))],env=env,text=True,capture_output=True,timeout=300)
    if expect:
        assert result.returncode and expect in result.stderr,(mode,expect,result.stderr[-1600:])
        return None
    assert result.returncode==0,(mode,result.stderr[-1600:])
    return [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]


def attach(rt, cfg, role="serving"):
    rt.extra_env.update(MODEL_UI_MYSQL_CONFIG=str(cfg),MODEL_UI_VAULT_KEY_FILE=str(cfg.parent/"vault.key"),MODEL_UI_DB_ROLE=role,
                        MODEL_UI_VAULT_DIR=str(cfg.parent/"credential-versions"))
    rt.startup_timeout=40
    rt.mydb=json.loads(cfg.read_text())["database"]


def enable(rt, source=None):
    cfg=rt.dir/"mysql.json"
    config(cfg)
    job(cfg,"init")
    if source:
        job(cfg,"import",source)
    job(cfg,"activate")
    attach(rt,cfg)


@contextlib.contextmanager
def temporary_mysql():
    """在不改变应用请求或断言的条件下复跑现有 HTTP 验收。"""
    original=Runtime.start
    def start(rt,*args,**kwargs):
        if not getattr(rt,"mydb",None):
            enable(rt)
        return original(rt,*args,**kwargs)
    try:
        Runtime.start=start
        yield
    finally:
        Runtime.start=original


def wide(rt, wide_key, keys):
    rows=",".join(f"('{i}','function','{wide_key}','层-{n:04}','层-{n:04}')" for n,i in enumerate(keys))
    dbsql("INSERT INTO catalog_categories(id,resource_kind,parent_id,display_name,name_key) VALUES "+rows+";",rt.mydb)
    count=int(dbsql("SELECT COUNT(*) FROM catalog_categories WHERE resource_kind='function'",rt.mydb))
    rows=",".join(f"(UUID(),'function','分类{n:05}','分类{n:05}')" for n in range(count,10001))
    dbsql("INSERT INTO catalog_categories(id,resource_kind,display_name,name_key) VALUES "+rows+";",rt.mydb)

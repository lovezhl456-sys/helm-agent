"""AC-018 专用隔离集群。容器、网络和测试卷仅由本脚本创建和回收。"""
from contextlib import ExitStack
from importlib.util import module_from_spec, spec_from_file_location
import json
import re
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import time
from uuid import uuid4

from gateway_desktop import outer

HELM=Path(__file__).resolve().parents[2]
MOCK=HELM/"deploy/runtime-egress.py"
spec=spec_from_file_location("egress_fixture",MOCK)
fixture=module_from_spec(spec)
spec.loader.exec_module(fixture)


def docker(*args, data=None, timeout=180):
    done=subprocess.run(["docker",*args],input=data,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout)
    if done.returncode:
        # 仅输出错误类与诊断码，不记录凭据和 JDBC 连接参数。
        line=(done.stderr or done.stdout).decode(errors="replace")
        error=[v[:200] for v in line.splitlines() if re.search("Exception|Error:|_FAILED|_INVALID|_MISMATCH",v)]
        message=re.sub(r"[A-Za-z0-9_-]{32,}","[hidden]"," ".join(error[-5:]))
        raise RuntimeError((args[0],done.returncode,message))
    return done.stdout.decode().strip()


class Cluster(ExitStack):
    def __init__(self,args):
        super().__init__()
        self.args=args
        self.label="helm-journey-"+uuid4().hex[:12]
        self.keys={name:secrets.token_hex(30) for name in ("v1","v2","tool1","tool2","signature","openai","deepseek")}
        self.api_id=None
        self.db_id=None
        self.active_mysql=False
        self.jobs=[]

    def clean(self,*args):
        subprocess.run(["docker",*args],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=False,timeout=30)

    def start(self,*args):
        server=docker("run","-d","--rm",*args)
        self.callback(self.clean,"stop","-t","3",server)
        return server

    def volume(self,name):
        key=docker("volume","create","--label","helm.test="+self.label,self.label+"-"+name)
        self.callback(self.clean,"volume","rm",key)
        return key

    def setup(self):
        self.temp=Path(self.enter_context(tempfile.TemporaryDirectory(prefix=self.label)))
        self.tls=fixture.certs(self.temp)
        self.private=self.label+"-internal"
        self.public=self.label+"-loop"
        for key,args in ((self.private,["--internal"]),(self.public,[])):
            value=docker("network","create",*args,key)
            self.callback(self.clean,"network","rm",value)
        self.sqlite=self.volume("source")
        self.vault=self.volume("credentials")
        flags=["--read-only","--tmpfs","/var/cache/nginx","--tmpfs","/var/run"]
        self.start(*flags,"--network",self.private,"--network-alias","frontend",self.args.frontend)
        self.inner=self.start(*flags,"--network",self.private,"--network-alias","inner","--mount",
                         f"type=bind,src={HELM}/deploy/gateway.conf,dst=/etc/nginx/conf.d/default.conf,readonly",self.args.nginx)
        addr=docker("inspect","--format","{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",self.inner)
        entry=self.temp/"outer.conf"
        entry.write_text(outer().replace("inner:8080",addr+":8080"))
        web=self.start(*flags,"-p","127.0.0.1::8080","--network",self.public,"--mount",
                       f"type=bind,src={entry},dst=/etc/nginx/conf.d/default.conf,readonly",self.args.nginx)
        docker("network","connect","--alias","outer",self.private,web)
        self.port=int(docker("port",web,"8080/tcp").rsplit(":",1)[1])
        assert self.port not in (8080,8794)
        if self.args.mysql:self.database()
        self.launch()

    def database(self):
        private=self.temp/"secrets"
        private.mkdir()
        client=private/"client"
        client.mkdir()
        password=secrets.token_hex(28)
        config=dict(host="mysql",port=3306,database="helm_test",user="helm",password=password,
                    generation=self.label,sslMode="DISABLED")
        for p,data in [(private/"root",secrets.token_hex(28)),(private/"password",password),
                       (client/"mysql.json",json.dumps(config)),(client/"vault.key",secrets.token_hex(32))]:
            p.write_text(data)
            p.chmod(0o444)
        for p in (client,private):
            p.chmod(0o555)
            self.callback(p.chmod,0o700)
        self.db_id=self.start("--network",self.private,"--network-alias","mysql","--tmpfs","/var/lib/mysql:size=1g",
                     "--mount",f"type=bind,src={private},dst=/run/secrets,readonly",
                     "-e","MYSQL_DATABASE=helm_test","-e","MYSQL_USER=helm","-e","MYSQL_PASSWORD_FILE=/run/secrets/password",
                     "-e","MYSQL_ROOT_PASSWORD_FILE=/run/secrets/root",self.args.mysql)
        t=time.monotonic()
        while time.monotonic()-t<80:
            try:
                if self.sql("SELECT 1")=="1":return
            except RuntimeError:
                pass
            time.sleep(.6)
        raise RuntimeError("MySQL 临时库未就绪")

    def sql(self,query):
        return docker("exec","-i",self.db_id,"sh","-ec",
            'export MYSQL_PWD="$(cat /run/secrets/password)"; exec mysql -N -B --protocol=tcp -h127.0.0.1 -uhelm helm_test',
            data=query.encode())

    def options(self,job=None):
        volume=self.vault if self.active_mysql else self.sqlite
        opts=["--network",self.private if job else "container:"+self.inner,"--read-only",
              "--tmpfs","/tmp:rw,noexec,nodev,nosuid,size=256m,mode=1777","--cap-drop=ALL","--cap-add=SETGID",
              "--cap-add=SETUID","--cap-add=SYS_CHROOT","--security-opt=no-new-privileges",
              "--mount",f"type=volume,src={volume},dst=/var/lib/helm"]
        env=dict(MODEL_UI_BIND="127.0.0.1:18080",MODEL_UI_GATEWAY_PORT=str(self.port),
                 MODEL_UI_MODEL_FILE="/tmp/models.json",MODEL_UI_QUALITY_SOURCES_FILE="/tmp/sources.json",
                 MODEL_UI_ALLOWED_ORIGINS=",".join([fixture.A,fixture.B,fixture.PROXY]),SSL_CERT_FILE="/tmp/trusted.pem")
        if getattr(self,"guarded",False):
            env["MODEL_UI_TEAM_BOOTSTRAP_FILE"]="/var/lib/helm/team-qa"
        if os.getenv("HELM_TEST_TRACE")=="1":
            env.update(MODEL_UI_ACCEPTANCE_PROBES="1",MODEL_UI_QUALITY_TRACE="1")
        if self.active_mysql:
            opts+=["--mount",f"type=bind,src={self.temp}/secrets/client,dst=/run/secrets,readonly"]
            env.update(MODEL_UI_MYSQL_CONFIG="/run/secrets/mysql.json",MODEL_UI_VAULT_KEY_FILE="/run/secrets/vault.key")
            if job:
                env["MODEL_UI_DB_JOB"]=job
                if job in ("import","reconcile"):
                    opts+=["--mount",f"type=volume,src={self.sqlite},dst=/source,readonly"]
                    env["MODEL_UI_SQLITE_SNAPSHOT"]="/source/test.sqlite"
        for key,value in env.items():
            opts+=["-e",key+"="+value]
        return [*opts,self.args.backend]

    def inside(self,script):
        return docker("exec","--user","10001:10001","-i",self.api_id,"python","-I","-B","-",data=script.encode())

    def launch(self):
        self.api_id=self.start(*self.options())
        # 合成密钥和短效私有 CA 只通过匿名管道到达独立容器的内存盘。
        source="KEYS="+repr(self.keys)+"\nTLS="+repr(self.tls)+"\n__name__='gateway_fixture'\n"+MOCK.read_text()+'''
configure()
while True:
    private("counts.pending",json.dumps(COUNTS)).replace("/tmp/counts.json")
    time.sleep(.05)
'''
        self.mock=subprocess.Popen(["docker","exec","--user","10001:10001","-i",self.api_id,"python","-I","-B","-"],
                         stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        self.mock.stdin.write(source.encode())
        self.mock.stdin.close()
        self.callback(self.collect,self.mock)
        self.callback(self.stop)
        t=time.monotonic()
        while time.monotonic()-t<40:
            if self.mock.poll() is not None:
                raise RuntimeError("回环模型与工具进程未启动")
            try:
                if self.inside("from pathlib import Path; import urllib.request; assert Path('/tmp/counts.json').is_file(); "
                               "print(urllib.request.urlopen('http://127.0.0.1:18080/api/model-ui/v1/health',timeout=2).status)")=="200":
                    return
            except RuntimeError:
                pass
            time.sleep(.25)
        logs=docker("logs","--tail","8",self.api_id)
        self.clean_check(logs)
        raise RuntimeError(("Java 未就绪",logs[-300:]))

    @staticmethod
    def collect(mock):
        try:mock.wait(timeout=4)
        except subprocess.TimeoutExpired:
            mock.terminate()
            mock.wait(timeout=3)
        mock.stderr.close()

    def stop(self):
        if self.api_id:
            current,self.api_id=self.api_id,None
            self.clean("stop","-t","4",current)

    def restart(self):
        self.stop()
        self.launch()

    def migrate(self):
        if not self.args.mysql:
            return self.restart()
        self.inside('''import sqlite3,os
src=sqlite3.connect("file:/var/lib/helm/workflows.sqlite3?mode=ro",uri=True)
dest=sqlite3.connect("/var/lib/helm/test.sqlite")
src.backup(dest)
dest.execute("PRAGMA journal_mode=delete")
assert dest.execute("PRAGMA integrity_check").fetchone()==("ok",)
dest.close()
src.close()
os.chmod("/var/lib/helm/test.sqlite",0o400)
''')
        self.stop()
        self.active_mysql=True
        for job in ("init","import","reconcile","activate"):
            print("starting",job,flush=True)
            value=docker("run","--rm",*self.options(job),timeout=240)
            self.clean_check(value)
            receipt=json.loads(value.splitlines()[-1])
            assert receipt["ok"] and receipt["job"]==job
            self.jobs.append(job)
            print("mysql",job,flush=True)
        self.launch()

    def diagnostics(self):
        info=subprocess.run(["docker","logs","--tail","1600",self.api_id],stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
        text=info.stdout.decode(errors="replace")
        self.clean_check(text)
        return [line[:190] for line in text.splitlines() if "Exception:" in line or "collation" in line or "JSON" in line or "syntax" in line or "local.modelui." in line][:12]

    def clean_check(self,raw):
        assert not any(secret in raw for secret in self.keys.values()),"公开回执包含未脱敏凭据"

    def counts(self):
        time.sleep(.12)
        return json.loads(self.inside("print(open('/tmp/counts.json').read())"))

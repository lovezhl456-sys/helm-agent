"""独立 MySQL 8.4、专用 CA 和主机名核验。只使用临时网络，不访问宿主的 MySQL。"""
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import urllib.request

from tests.support.runtime_support import ROOT, await_value, free_port

from tests.paths import HELM
from tests.support.scripts import load_script

setup = load_script(HELM / "deploy/prepare.py")


def run():
    port=free_port()
    project="helm_tls_"+secrets.token_hex(5)
    with tempfile.TemporaryDirectory(prefix="helm-verify-tls-") as tmp:
        private=Path(tmp)/"private"
        setup.prepare(private)
        env={**os.environ,"HELM_PORT":str(port),"HELM_PRIVATE_DIR":str(private),"COMPOSE_PROJECT_NAME":project}
        cli=["docker","compose","-p",project,"-f","compose.external.yaml"]
        def call(*args, check=True):
            result=subprocess.run(args,cwd=HELM,env=env,capture_output=True,text=True,timeout=160)
            if check and result.returncode:
                raise AssertionError((args[:3],result.stderr[-550:],result.stdout[-350:]))
            return result
        keytool=ROOT/"target/java-toolchain/jdk/bin/keytool"
        ca=private/"ca.pem"
        ca_key=private/"ca.key"
        call("openssl","req","-x509","-nodes","-newkey","rsa:2048","-days","2","-subj","/CN=Helm ephemeral CA",
             "-addext","basicConstraints=critical,CA:TRUE","-keyout",str(ca_key),"-out",str(ca))
        certs=private/"mysql"
        csr=private/"server.csr"
        host="external-mysql"
        call("openssl","req","-nodes","-newkey","rsa:2048","-subj","/CN="+host,
             "-keyout",str(certs/"server.key"),"-out",str(csr))
        ext=private/"extensions"
        ext.write_text("subjectAltName=DNS:"+host+"\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\n")
        call("openssl","x509","-req","-in",str(csr),"-CA",str(ca),"-CAkey",str(ca_key),"-CAcreateserial",
             "-days","2","-extfile",str(ext),"-out",str(certs/"server.crt"))
        shutil.copyfile(ca,certs/"ca.pem")
        for item in certs.iterdir():
            item.chmod(0o444)
        trust_pwd=secrets.token_hex(28)
        secret=private/"pwd"
        secret.write_text(trust_pwd)
        store=private/"ca.p12"
        call(str(keytool) if keytool.exists() else "keytool","-importcert","-alias","lab","-storetype","PKCS12",
             "-keystore",str(store),"-storepass:file",str(secret),"-file",str(ca),"-noprompt")
        def endpoint(role,hostname):
            file=private/role/"mysql.json"
            cfg=json.loads(file.read_text())
            cfg.update(host=hostname,sslMode="VERIFY_IDENTITY",trustStore="/run/secrets/ca.p12",trustStorePassword=trust_pwd)
            file.unlink()
            setup.write(file,cfg)
        for role in ("migrate","verify","serving"):
            shutil.copyfile(store,private/role/"ca.p12")
            (private/role/"ca.p12").chmod(0o444)
            endpoint(role,host)
        cid=None
        try:
            services=call(*cli,"config","--services").stdout.splitlines()
            assert set(services)=={"backend","nginx","frontend","migrate"}
            call(*cli,"create","--no-build","frontend")
            cid=call("docker","run","--rm","-d","--network",project+"_egress","--network-alias",host,
                "--network-alias","wrong-mysql","--tmpfs","/var/lib/mysql:rw,size=1g",
                "-e","MYSQL_DATABASE=helm","-e","MYSQL_USER=helm_schema",
                "-e","MYSQL_ROOT_PASSWORD_FILE=/run/secrets/root","-e","MYSQL_PASSWORD_FILE=/run/secrets/schema",
                "-v",str(certs)+":/run/secrets:ro","-v",str(certs/"accounts.sql")+":/docker-entrypoint-initdb.d/10-accounts.sql:ro",
                env.get("HELM_MYSQL_IMAGE","mysql:8.4"),"--mysqlx=OFF","--require-secure-transport=ON",
                "--ssl-ca=/run/secrets/ca.pem","--ssl-cert=/run/secrets/server.crt","--ssl-key=/run/secrets/server.key").stdout.strip()
            def sql(text):
                return call("docker","exec",cid,"sh","-c",'MYSQL_PWD="$(cat /run/secrets/schema)" mysql --ssl-mode=REQUIRED -h127.0.0.1 -uhelm_schema helm -N -e "$1"',"_",text,check=False)
            await_value(lambda: sql("SELECT VERSION()").stdout,lambda s:s.startswith("8.4."),timeout=50)
            config_path=private/"migrate/mysql.json"
            original_config=json.loads(config_path.read_text())
            config_path.unlink()
            setup.write(config_path,dict(host="mysql",port=3306,user="helm_schema",database="helm",password="fixture-only",
                                    generation="tls-test-target",sslMode="DISABLED"))
            insecure=call(*cli,"run","--rm","-e","MODEL_UI_DB_JOB=init","migrate",check=False)
            assert insecure.returncode!=0 and "MYSQL_EXTERNAL_TLS_REQUIRED" in insecure.stderr+insecure.stdout
            config_path.unlink()
            setup.write(config_path,original_config)
            endpoint("migrate","wrong-mysql")
            wrong=call(*cli,"run","--rm","-e","MODEL_UI_DB_JOB=init","migrate",check=False)
            assert wrong.returncode!=0 and "MYSQL_JOB_FAILED" in wrong.stderr+wrong.stdout
            assert sql("SHOW TABLES").stdout==""
            endpoint("migrate",host)
            for action in ("init","activate"):
                call(*cli,"run","--rm","-e","MODEL_UI_DB_JOB="+action,"migrate")
            call(*cli,"up","--no-build","-d")
            def health():
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/model-ui/v1/health",timeout=3) as res:
                        return json.load(res)
                except OSError:
                    return {}
            ready=await_value(health,lambda x:x.get("writeReady"),timeout=50)
            assert ready["database"]=="mysql"
            assert set(call(*cli,"ps","--services","--status","running").stdout.splitlines())=={"backend","nginx","frontend"}
            assert int(sql("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='helm'").stdout)==82
            cipher=sql("SHOW STATUS LIKE 'Ssl_cipher'").stdout.split()[-1]
            assert cipher.strip()
            print("外置库 3 服务正常，82 表。自签测试 CA 下错误主机名在写入前失败，正确主机名验证后读写就绪。",cipher)
        finally:
            call(*cli,"stop",check=False)
            if cid:
                call("docker","stop","-t","8",cid,check=False)
            call(*cli,"down","--volumes",check=False)


if __name__=="__main__":
    run()

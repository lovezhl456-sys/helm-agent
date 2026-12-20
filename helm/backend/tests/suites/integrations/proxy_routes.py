"""代理只允许连接本次测试创建的单个 TLS 替身，统计 CONNECT 和上游 POST。"""
import contextlib
import json
import select
import socket
import socketserver
import subprocess
import tempfile
import threading
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tests.support.runtime_support import FIXTURE_KEY, Mock, Runtime, free_port, model_graph


def certificates(root):
    ca=root/"ca.pem";key=root/"server.key";cert=root/"server.pem"
    conf=root/"ca.conf"
    conf.write_text("[req]\ndistinguished_name=dn\nx509_extensions=ca\n[dn]\n[ca]\nbasicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign,cRLSign\n")
    ext=root/"server.ext"
    ext.write_text("basicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectAltName=IP:127.0.0.1,DNS:localhost\n")
    def openssl(*args):
        subprocess.run(["openssl",*map(str,args)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    openssl("req","-x509","-newkey","rsa:2048","-nodes","-days","2","-subj","/CN=Model UI test root","-keyout",root/"ca.key","-out",ca,"-config",conf)
    openssl("req","-new","-newkey","rsa:2048","-nodes","-subj","/CN=localhost","-keyout",key,"-out",root/"server.csr")
    openssl("x509","-req","-in",root/"server.csr","-CA",ca,"-CAkey",root/"ca.key","-CAcreateserial","-days","2","-out",cert,"-extfile",ext)
    return ca,(cert,key)


def relay(client, upstream):
    try:
        while True:
            readable,_,_=select.select([client,upstream],[],[],4)
            if not readable:return
            for src in readable:
                block=src.recv(32768)
                if not block:return
                (upstream if src is client else client).sendall(block)
    except OSError:
        pass


def routes(binary):
    with tempfile.TemporaryDirectory(prefix="model-ui-test-ca-") as root:
        ca,tls=certificates(Path(root))
        mock=Mock(tls=tls)
        allowed=mock.server.server_address
        seen=[];socks=[]
        class Gate(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_CONNECT(self):
                if self.path!=f"{allowed[0]}:{allowed[1]}":
                    self.send_error(403);return
                with socket.create_connection(allowed,timeout=2) as upstream:
                    seen.append(self.path)
                    self.send_response(200,"Connection Established");self.end_headers()
                    relay(self.connection,upstream)
        class SocksGate(socketserver.StreamRequestHandler):
            def handle(self):
                if self.rfile.read(1)!=b"\x05":return
                methods=self.rfile.read(self.rfile.read(1)[0])
                if 0 not in methods:return
                self.wfile.write(b"\x05\x00")
                if self.rfile.read(3)!=b"\x05\x01\x00":return
                kind=self.rfile.read(1)
                if kind==b"\x01":host=socket.inet_ntoa(self.rfile.read(4))
                elif kind==b"\x03":host=self.rfile.read(self.rfile.read(1)[0]).decode("ascii")
                else:return
                port=int.from_bytes(self.rfile.read(2),"big")
                if host not in {"localhost","127.0.0.1"} or port!=allowed[1]:return
                with socket.create_connection(allowed,timeout=2) as upstream:
                    socks.append(host)
                    self.wfile.write(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")
                    relay(self.connection,upstream)
        gate=ThreadingHTTPServer(("127.0.0.1",0),Gate)
        sg=socketserver.ThreadingTCPServer(("127.0.0.1",0),SocksGate);sg.daemon_threads=True
        for srv in (gate,sg):threading.Thread(target=srv.serve_forever,daemon=True).start()
        proxy="http://127.0.0.1:"+str(gate.server_port)
        rt=Runtime(binary,mock)
        dead=f"http://127.0.0.1:{free_port()}"
        rt.extra_env={"SSL_CERT_FILE":str(ca),"HTTPS_PROXY":dead,"HTTP_PROXY":dead,"ALL_PROXY":dead,"NO_PROXY":"","no_proxy":""}
        rt.extra_env["MODEL_UI_TEST_PROXY_ORIGINS"]=",".join([proxy,dead,"socks5h://127.0.0.1:"+str(sg.server_address[1])])
        try:
            conf=json.loads((rt.dir/"model.json").read_text())
            conf["providers"]["deepseek"].pop("proxy_url")
            conf["providers"]["openai"]["proxy_url"]=proxy
            rt.write_config(conf);rt.start()
            def run(provider):
                m="gpt-6.2-sol" if provider=="openai" else "deepseek-flash"
                i=rt.create(model_graph(provider,m))
                return rt.wait(i)
            def ok(provider):
                before=len(mock.posts)
                s=run(provider)
                assert s["run"]["status"]=="succeeded",(provider,s["error"])
                assert len(mock.posts)==before+1 and mock.posts[-1][2]=="Bearer "+FIXTURE_KEY+"-"+provider
            ok("openai");assert len(seen)==1
            ok("deepseek");assert len(seen)==1
            conf["providers"]["openai"]["proxy_url"]=None
            conf["providers"]["deepseek"]["proxy_url"]=proxy
            rt.write_config(conf)
            ok("openai");assert len(seen)==1
            ok("deepseek");assert len(seen)==2
            conf["providers"]["openai"].pop("proxy_url")
            rt.write_config(conf)
            ok("openai");assert len(seen)==2 and not socks
            conf["providers"]["openai"]["proxy_url"]="socks5h://127.0.0.1:"+str(sg.server_address[1])
            conf["providers"]["openai"]["base_url"]=mock.url.replace("127.0.0.1","localhost")+"/openai"
            rt.write_config(conf);ok("openai");assert socks==["localhost"]
            # 还原 HTTP 代理验收的原始回环地址，确保本例只改变代理的可用性。
            conf["providers"]["openai"]["base_url"]=mock.url+"/openai"
            conf["providers"]["openai"]["proxy_url"]=dead
            rt.write_config(conf)
            before=len(mock.posts);bad=run("openai")
            assert bad["error"]["code"]=="MODEL_OUTCOME_UNKNOWN" and len(mock.posts)==before
            public=rt.api("GET","/health")[1]
            assert proxy not in json.dumps(public) and "proxy_url" not in str(public)
            conf["providers"]["openai"]["proxy_url"]="ftp://private-user:private-secret@127.0.0.1:1"
            rt.write_config(conf);health=rt.api("GET","/health")[1]
            assert health["modelConfigError"] and "private-secret" not in str(health)
            print("proxy: TLS OpenAI via HTTP CONNECT; DeepSeek direct despite environment; reversed overrides; SOCKS5h; unavailable proxy yields 0 origin POST; no proxy URL in API",flush=True)
        finally:
            rt.close()
            for srv in (gate,sg):srv.shutdown();srv.server_close()
            mock.close()

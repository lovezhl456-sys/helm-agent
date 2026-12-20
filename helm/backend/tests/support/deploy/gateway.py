"""用本地临时容器内的网关发请求。只在人工创建的隔离环境中使用。"""
import http.client
import json
from types import SimpleNamespace
from urllib.parse import urlencode

from tests.support.identity import uid
from tests.support.quality.quality_support import Lab


PREFIX="/api/model-ui/v1"


class Gateway(Lab):
    def __init__(self,services):
        self.services=services
        self.key=services.keys["signature"]
        self.origin="http://127.0.0.1:"+str(services.port)
        self.rt=self
        self.model=SimpleNamespace(answers={})
        self.reset()

    def reset(self):
        if hasattr(self,"client"):self.client.close()
        self.client=http.client.HTTPConnection("127.0.0.1",self.services.port,timeout=160)

    def raw(self,method,path,data=None,headers=None):
        self.client.request(method,PREFIX+path,data,headers or {})
        r=self.client.getresponse()
        body=r.read()
        self.services.clean_check(body.decode())
        return r.status,{k.lower():v for k,v in r.getheaders()},body

    def api(self,method,path,data=None,key=None):
        c,_,raw=self.raw(method,path,None if data is None else json.dumps(data,ensure_ascii=False).encode(),
                         {"Content-Type":"application/json","Origin":self.origin,"Idempotency-Key":key or uid()})
        if c>=500:
            raise RuntimeError((method,path,c,self.services.diagnostics(),raw[:250]))
        return c,json.loads(raw) if raw else None

    def send(self,path,data=None,method=None,key=None,expected=(200,201,202)):
        code,value=self.api(method or ("GET" if data is None else "POST"),path,data,key)
        assert code in expected,(path,code,str(value)[:280])
        return value

    def directory(self,collection,**filters):
        return self.send("/catalog/"+collection+"/items?"+urlencode(filters))["items"]

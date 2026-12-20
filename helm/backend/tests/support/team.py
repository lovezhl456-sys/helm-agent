"""在临时库初始化团队并通过会话调用后端。"""
import json
import secrets
from tests.support.identity import uid


class Member:
    def __init__(self,rt,token=None):
        self.rt=rt
        self.cookie=""
        if token:
            self.principal=self.call("POST","/team/session",{"accessKey":token})["member"]

    def call(self,method,path,body=None,status=None,extra=None):
        headers={"Origin":self.rt.origin,"Content-Type":"application/json","Idempotency-Key":uid(),**(extra or {})}
        if self.cookie:headers["Cookie"]=self.cookie
        buf=json.dumps(body,ensure_ascii=False).encode() if body is not None else None
        code,meta,raw=self.rt.raw(method,path,buf,headers)
        answer=json.loads(raw) if raw else {}
        assert (code==status if status else 200<=code<300),(path,code,answer.get("error",{}).get("code"))
        if 'set-cookie' in meta:
            cookie=meta['set-cookie']
            assert 'HttpOnly' in cookie and 'SameSite=Strict' in cookie
            self.cookie=cookie.split(';')[0]
        return answer


def enable(rt):
    path=rt.dir/"team-bootstrap"
    secret=secrets.token_urlsafe(38)
    path.write_text(secret);path.chmod(0o600)
    rt.end()
    rt.extra_env['MODEL_UI_TEAM_BOOTSTRAP_FILE']=str(path)
    rt.start()
    return secret

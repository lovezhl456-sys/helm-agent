"""009 临时库、服务与签名适配器。测试均使用独立 Origin。"""
import contextlib,datetime,hashlib,hmac,json,os,secrets,shutil,sqlite3,time,uuid
from pathlib import Path
from runtime_support import ROOT, Runtime, await_value, TERMINAL, graph, prepare_encoder
from quality_fixtures import QualityModel,FIXTURE

def uid():
    return str(uuid.uuid4())

def stamp():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='milliseconds').replace('+00:00','Z')

class Lab:
    def __init__(self,seed=True,simulate_decisions=True,**options):
        self.seed=seed
        self.model=QualityModel()
        self.key=secrets.token_hex(32)
        self.rt=Runtime(ROOT/'deploy/java-test-service.sh',self.model)
        # 只放宽 macOS 并发拉起多个隔离 JVM 时的启动等待，业务结果与超时断言保持不变。
        self.rt.startup_timeout=30
        self.encoder=prepare_encoder(self.rt)
        self.rt.extra_env.update(MODEL_UI_QUALITY_SOURCES=json.dumps({'fixture':{'key':self.key,'agents':['*'],'operations':[2,6,15,37]}}))
        # 仅临时验收服务显式使用合成样本。生产与默认服务均不设置这个开关。
        if simulate_decisions:
            self.rt.extra_env["MODEL_UI_TEST_DECISIONS"]="1"
        jar=options.get('jar') or os.getenv('MODEL_UI_QUALITY_JAR')
        if jar:shutil.copy2(jar,self.rt.dir/'acceptance-service.jar')
    def __enter__(self):
        try:
            self.rt.start()
            if self.seed:
                self.agent=self.new_agent()
                self.release=self.register(self.agent)
            return self
        except BaseException:
            self.__exit__(None,None,None)
            raise
    def __exit__(self,*args):
        try:self.rt.close()
        finally:self.model.close()
    def new_agent(self,config=None):
        raw={'name':FIXTURE['agent']+' '+uid()[:4],'persona':'根据退款实际状态答复，不能提前承诺。','opening':'请问要查询哪笔退款？'}
        raw.update(config or {})
        code,agent=self.rt.api('POST','/agents',{'id':uid(),'config':raw})
        assert code==201,(code,agent)
        return agent['id']
    def register(self,a):
        summary=self.call('GET',f'/agents/{a}/releases')
        body={k:summary[k] for k in ('agentRevision','workflowRevision','dependencyDigest')}
        return self.call('POST',f'/agents/{a}/releases',{**body,'reason':'首次确认稳定版本'},201)['releaseId']
    def signed(self,method,path,data,key,source='fixture',ts=None):
        ts=str(ts or int(time.time()))
        raw='\n'.join([method,'/api/model-ui/v1/quality'+path,source,ts,key,hashlib.sha256(data).hexdigest()])
        signature=hmac.new(self.key.encode(),raw.encode(),hashlib.sha256).hexdigest()
        return {'X-Quality-Source':source,'X-Quality-Timestamp':ts,'X-Quality-Signature':signature}
    def call(self,method,path,body=None,code=None,key=None,source=False):
        key=key or uid()
        data=json.dumps(body,ensure_ascii=False,separators=(',',':')).encode() if body is not None else b''
        headers={'Origin':self.rt.origin,'Content-Type':'application/json','Idempotency-Key':key}
        if source:headers.update(self.signed(method,path,data,key,source if isinstance(source,str) else 'fixture'))
        status,_,raw=self.rt.raw(method,'/quality'+path,data,headers)
        assert self.key.encode() not in raw
        obj=json.loads(raw) if raw else {}
        if not (status in code if isinstance(code,(tuple,list,set)) else status==code if code is not None else 200<=status<300):
            raise AssertionError((method,path,status,str(obj)[:900]))
        return obj
    def turn(self,message='查询退款进度',session=None,**extra):
        agent=extra.pop('agentId',self.agent)
        body={'message':message,'turnId':uid(),'channel':'support','occurredAt':stamp(),**extra}
        return self.call('POST',f'/agents/{agent}/sessions/{session or uid()}/turns',body,source=True)
    def wait(self,runId):
        return await_value(lambda:self.call('GET','/requests/'+runId),lambda d:d['request']['status'] in TERMINAL,timeout=30)
    def sql(self,query,args=()):
        return self.rt.sql(query,args)
    def edit(self,query,args=()):
        with contextlib.closing(sqlite3.connect(self.rt.dir/'workflows.sqlite3')) as db:
            db.execute(query,args)
            db.commit()


# 共享的版本、资产与回放夹具，不依赖具体用例模块。
def policy(lab, **sections):
    path = f"/agents/{lab.agent}/policy"
    old = lab.call("GET", path)
    return lab.call("PUT", path, {"expectedRevision": old["revision"], "sections": sections})


def publish(lab, item="refund", **extra):
    base = f"/agents/{lab.agent}/standards/drafts"
    items = [{"itemId": item, "title": "核对退款状态", "condition": "询问退款时间",
              "judge": "核实实际到账时间", "evidence": ["退款回执"]}]
    draft = lab.call("POST", base, {"generationMode": "manual", "items": items})
    return lab.call("POST", base + "/" + draft["draftId"] + "/decisions",
                    {"decision": "approve", "expectedRevision": draft["revision"], **extra})


FIXTURES = Path(__file__).with_name("fixtures") / "quality"
CHANGES = json.loads((FIXTURES / "changes.json").read_text())


def until(lab, path, states, timeout=35):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        row = lab.call("GET", path)
        if row["status"] in states:
            return row
        if row["status"] in {"failed", "cancelled", "rejected"}:
            raise AssertionError((path, row.get("error"), row.get("status")))
        time.sleep(.1)
    raise AssertionError((path, "timeout", row.get("status")))


def create(lab, patch, **extra):
    return lab.call("POST", f"/agents/{lab.agent}/repairs", {
        "baseReleaseId": lab.release, "dependencySelection": patch, **extra})


def qualified(lab):
    if not lab.call("GET", f"/agents/{lab.agent}/policy").get("activeVersion"):
        publish(lab, "refund")
    policy(lab, repairMode="auto", gates=[{"itemId": "refund", "mode": "observe"}])
    lab.model.answers["回归评测"] = {"scores": [{"itemId": "refund", "status": "pass", "reason": "测试回执"}]}
    existing = lab.call("GET", f"/requests?agentId={lab.agent}")["items"]
    turn = next((t for t in existing if t["status"] == "succeeded"), None)
    if turn is None:
        turn = lab.turn()
        lab.wait(turn["runId"])
    req = create(lab, CHANGES[1], cases=[{"runId": turn["runId"]}])
    repair = until(lab, "/repairs/" + req["repairId"], {"completed"})
    candidate = lab.call("GET", "/candidates/" + repair["candidateId"])
    batch = until(lab, "/replays/" + repair["batchIds"][0], {"completed"})
    gate = lab.call("GET", "/gates/" + batch["gateId"])
    assert gate["decision"] == "pass", gate
    return dict(candidateId=repair["candidateId"], gateId=gate["gateId"],
                reportDigest=gate["reportDigest"], releaseId=candidate["releaseId"],
                batchId=batch["batchId"], runId=turn["runId"], standardVersion=batch["targetStandardVersion"])


def asset(lab, method, route, body=None, expected=(200, 201)):
    status, value = lab.rt.api(method, route, body, uid())
    assert status in expected, (route, status, str(value)[:280])
    return value


def prepare(lab, config):
    lab.agent = lab.new_agent(config)
    lab.release = lab.register(lab.agent)
    publish(lab)
    policy(lab, repairMode='auto', gates=[dict(itemId='refund', mode='must')])
    lab.model.answers.clear()
    lab.model.answers['回归评测'] = {'scores': [dict(itemId='refund', status='pass', reason='版本流转测试')]}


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


def boot_business(lab, tool, function=None):
    server = lab.rt.api('POST', '/mcp/servers', {'name':'验收工具','endpoint':tool.url+'/mcp',
                         'token':'test-mcp-credential','tools':[tool.echo]})[1]
    def asset(name, method, path, output, datatype):
        definition = {'name':name, 'url':lab.model.url + path, 'method':method, 'auth':{'mode':'none'},
                      'inputs':[{'name':'customer','in':'body' if method=='POST' else 'query',
                                 'target':'customer','type':'string'}],
                      'outputs':[{'name':output,'type':datatype,'path':output}]}
        status, data = lab.rt.api('POST','/http-apis', {'id':uid(),'definition':definition})
        assert status == 201, data
        return data['id']
    write = asset('发券', 'POST', '/issue','status','string')
    read = asset('查券', 'GET', '/lookup','count','integer')
    sandbox = asset('隔离查券', 'GET', '/isolated','count','integer')
    flow = graph('发券流程', '{{apiResult.count}}')
    for name, target in [('issue',write),('lookup',read)]:
        flow['nodes'].append({'id':name,'type':'api','x':100,'y':20,'config':{'apiId':target,
                              'bindings':{'customer':{'source':'literal','value':'U17'}}}})
    flow['edges']=[{'id':a+'_'+b,'from':a,'to':b,'port':'next'} for a,b in
                   [('in','issue'),('issue','lookup'),('lookup','out')]]
    if function:
        flow['nodes'].append({'id':'calculate','type':'function','x':170,'y':100,
                              'config':{'functionId':function,'functionVersion':'1',
                                        'bindings':{'value':{'source':'literal','value':17}}}})
        flow['edges'][-1].update(to='calculate')
        flow['edges'].append({'id':'to_out','from':'calculate','to':'out','port':'next'})
    status, saved=lab.rt.api('POST','/workflows',{'graph':flow},uid())
    assert status==201,saved
    cfg={'tools':[server['id']+'/echo'],'flows':[{'workflowId':saved['id'],'intent':'refund',
         'description':'办理退款','priority':10,'rule':{'kind':'rule','priority':90,
         'field':'question','op':'contains','value':'退款'}}]}
    lab.agent=lab.new_agent(cfg)
    lab.release=lab.register(lab.agent)
    lab.model.tool=True
    lab.model.intent='refund'
    return write,read,sandbox,server,saved

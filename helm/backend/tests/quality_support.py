"""009 临时库、服务与签名适配器。测试均使用独立 Origin。"""
import contextlib,datetime,hashlib,hmac,json,os,secrets,shutil,sqlite3,time,uuid
from pathlib import Path
from runtime_support import ROOT,Runtime,await_value,TERMINAL
from quality_fixtures import QualityModel,FIXTURE
from agent_workspace import prepare_encoder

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

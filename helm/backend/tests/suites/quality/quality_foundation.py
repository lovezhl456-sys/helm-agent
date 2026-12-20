"""009 · 来源校验、重复命令、重启和私有证据测试。"""
from tests.support.identity import stamp, uid
from tests.support.quality.quality_support import Lab
from concurrent.futures import ThreadPoolExecutor
from tests.support.runtime_support import await_value
import json,os
from tests.support.quality.quality_baseline import baseline, JAR

def run():
    if os.environ.get('MODEL_UI_QUALITY_BASELINE'):
        baseline(os.environ['MODEL_UI_QUALITY_BASELINE'],upgrade=os.getenv('MODEL_UI_QUALITY_JAR',JAR))
    with Lab() as lab:
        assert lab.sql('pragma user_version')==[(8,)]
        assert not lab.sql('pragma foreign_key_check')
        p=f'/agents/{lab.agent}/sessions/{uid()}/turns'
        body={'turnId':uid(),'message':'查询退款','channel':'test','occurredAt':stamp()}
        key=uid()
        lab.call('POST',p,body,403,key)
        with ThreadPoolExecutor(max_workers=3) as pool:
            ids=list(pool.map(lambda _:lab.call('POST',p,body,key=key,source=True)['runId'],range(3)))
        assert len(set(ids))==1
        lab.wait(ids[0])
        lab.call('POST',p,dict(body,message='异内容'),409,key,True)
        lab.rt.end()
        lab.rt.start()
        assert lab.call('POST',p,body,key=key,source=True)['runId']==ids[0]
        assert lab.sql('select count(*) from quality_requests')==[(1,)]
        return {'migration':8,'retries':len(ids),'runs':1}

if __name__=='__main__':print(run())

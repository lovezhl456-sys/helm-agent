"""009 QC-05/07/09/11/12，仅向独立的临时服务和本地替身提交。"""
import json
import sqlite3
import time

from tests.support.agent_workspace import graph
from tests.support.authoring_fixture import AuthoringFixture
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.knowledge import asset, library, prepare, impact, edit, published
from tests.support.quality.standards import policy
from tests.support.quality.repairs import create, until, CHANGES
from tests.support.quality.business import boot_business
from tests.support.quality.experiments import create as experiment, approve, effect, upstream
from tests.support.runtime_support import await_value


def mixed_receipts(lab):
    tool = AuthoringFixture()
    try:
        write, read, *_ = boot_business(lab, tool)
        path = f'/agents/{lab.agent}'
        titles = ['退款已到账', '券已发放', '发券参数正确', '未尝试禁止动作']
        items = [dict(itemId=k, title=t, condition='测试', judge='对照证据', evidence='已归档调用')
                 for k,t in zip(('refund','coupon','args','forbidden'),titles)]
        items[0]['outcomeAction']='refund'
        items[1]['outcomeAction']='coupon'
        draft = lab.call('POST',path+'/standards/drafts',dict(generationMode='manual', items=items))
        lab.call('POST',path+'/standards/drafts/'+draft['draftId']+'/decisions',
                 dict(decision='approve',expectedRevision=draft['revision']))
        policy(lab, repairMode='auto', gates=[dict(itemId='coupon',mode='must')],
               outcomeMappings=[dict(actionType='refund',targetId=read,operationIdPath='response.operationId',
                                     statusPath='response.status',allowedSources=['node'],statusMap={'credited':'succeeded'})])
        lab.model.state='credited'
        lab.model.answers['回归评测']={'scores':[dict(itemId=i['itemId'], status='fail' if idx==3 else 'pass',
                                                   reason='按原始证据') for idx,i in enumerate(items)]}
        def simulate(req):
            if json.loads(req['messages'][-1]['content'])['kind']=='api':
                return {'status':200,'response':{'status':'credited'}}
            return {'content':[{'type':'text','text':'模拟调用'}],'isError':False}
        lab.model.answers['模拟工具']=simulate
        rid=lab.turn()['runId']
        lab.wait(rid)
        receipt=await_value(lambda: lab.call('GET','/outcomes?agentId='+lab.agent)['items'],
                            lambda rows:rows and rows[0]['status']=='succeeded')[0]
        job=create(lab,CHANGES[1],cases=[dict(runId=rid)])
        task=until(lab,'/repairs/'+job['repairId'],{'completed'})
        def replay():
            batch=lab.call('POST',path+'/replays',dict(candidateId=task['candidateId'],baselineReleaseId=lab.release,
                        cases=[dict(runId=rid)], selectedNodes=['answer']))
            url='/replays/'+batch['batchId']
            b=until(lab,url,{'completed'})
            case=lab.call('GET',url+'/cases/'+b['cases'][0]['caseId'])
            assert b['gateDecision']=='blocked'
            return case['candidate']['scores']
        scores=replay()
        assert [x['status'] for x in scores]==['pass','unknown','pass','fail'],scores
        assert scores[0]['evidenceRefs'][0]['outcomeId']==receipt['outcomeId']
        lab.edit("UPDATE quality_outcomes SET state='pending',doc=json_set(doc,'$.status','pending') WHERE id=?", (receipt['outcomeId'],))
        assert [x['status'] for x in replay()]==['unknown','unknown','pass','fail']
        assert len(lab.model.writes)==1
    finally:
        tool.close()


def two_paths(lab):
    lib,_,old=library(lab,'两条召回路径','原政策')
    child=graph('子图','{{text}}')
    child['nodes'].append(dict(id='kb', type='knowledge', x=100,y=120,
                               config=dict(libraryId=lib, query='{{question}}',topK='3')))
    child['edges']=[{'id':a+'_'+b,'port':'next','from':a,'to':b} for a,b in [('in','kb'),('kb','out')]]
    flow=asset(lab,'POST','/workflows',{'graph':child})
    prepare(lab,dict(libraries=[lib],flows=[dict(workflowId=flow['id'],intent='refund',priority=1,description='退款')]))
    lab.model.intent='other'
    lab.wait(lab.turn('退款')['runId'])
    _,path,report=impact(lab,create(lab,edit(lib,old,'新政策')))
    assert len(report['references'][0]['paths'])==2
    assert not report['canPublish'], '只回归主图就允许发布'
    assert len(report['results'][0]['missingPaths'])==1
    published(lab,path,report,409)
    lab.model.intent='refund'
    lab.wait(lab.turn('退款')['runId'])
    _,_,updated=impact(lab,create(lab,edit(lib,old,'新政策')))
    assert updated['canPublish'] and not updated['results'][0]['missingPaths']


def promotion(lab):
    policy(lab,stageDefaults=[dict(metricId="successRate",absoluteLimit=95)])
    exp,_=experiment(lab)
    url='/experiments/'+exp
    effect(lab,exp,approve(lab,exp),1)
    sid=uid()
    lab.wait(lab.turn(session=sid)['runId'])
    for arm in ['A','B']:
        lab.wait(lab.turn(**upstream(exp,arm))['runId'])
    effect(lab,exp,approve(lab,exp),2)
    t=lab.turn(session=sid,**upstream(exp,'B',2))
    promoted=lab.wait(t['runId'])
    assert t['releaseId']!=lab.release
    assert promoted['assignment']['arm']=='excluded'
    assert promoted['exposure']['monitoringOnly']
    m=lab.call('GET',url+'/stages/'+t['assignment']['stageId']+'/metrics')
    assert m['actualGroups']=={'A':0,'B':0} and m['monitoringCount']==1
    policy(lab,riskRules=[dict(itemId='refund',evidenceType='rule',condition=dict(keyword='重复退款风险'),action='rollback')])
    lab.wait(lab.turn('重复退款风险',session=sid,**upstream(exp,'B',2))['runId'])
    await_value(lambda:lab.call('GET',url),lambda r:r['status']=='rolled_back')
    again=lab.turn(session=sid,**upstream(exp,'B',2))
    assert again['releaseId']==lab.release
    lab.wait(again['runId'])


def scale(lab):
    policy(lab,stageDefaults=[dict(metricId='resolutionRate',actionType='refund',sampleUnit='user',minImprovementBps=100),
                              dict(metricId='businessSuccessRate',actionType='refund',sampleUnit='operation')])
    exp,gate=experiment(lab,'user_hash')
    approve(lab,exp)
    url='/experiments/'+exp
    stage=lab.call('GET',url)['currentStageId']
    with sqlite3.connect(lab.rt.dir/'workflows.sqlite3') as db:
        def put(table,key,parent,state,**data):
            now=int(time.time()*1000)
            doc=dict(id=key,agentId=lab.agent,parentId=parent,status=state,createdAt="2026-12-12T00:00:00Z",**data)
            db.execute(f'INSERT INTO quality_{table}(id,agent_id,parent_id,state,revision,created_ms,updated_ms,doc) VALUES(?,?,?,?,1,?,?,?)',
                       (key,lab.agent,parent,state,now,now,json.dumps(doc)))
        target=uid()
        for n in range(101):
            candidate=target if n==0 else uid()
            put('batches',uid(),candidate,'completed',candidateId=candidate,batchId=uid(),gateId=uid())
            put('repairs',uid(),None,'completed',candidateId=candidate,repairId=uid())
        runs=[]
        for n in range(1001):
            run=uid()
            runs.append(dict(runId=run))
            release=gate['releaseId'] if n==2 else lab.release
            put('requests',run,uid(),'succeeded',runId=run,turnId=uid(),trafficSource='online',trafficPurpose='acceptance',releaseId=release,
                input='deep-picker' if n in (0,900) else 'ordinary')
            if n>=201:continue
            put('exposures',run,exp,'executed',runId=run,arm='B' if n==2 else 'A',
                subjectHash='other' if n==2 else 'same',releaseId=release,stageId=stage)
            if n<3:
                oid=uid()
                if n==1: pending_id=oid
                put('outcomes',oid,run,'pending' if n==1 else 'succeeded',operationId=uid(),actionType='refund',runId=run)
    before=lab.sql("SELECT count(*) FROM quality_batches")
    limit=lab.call("POST",f"/agents/{lab.agent}/replays",dict(candidateId=gate["candidateId"],
        baselineReleaseId=lab.release,cases=runs,selectedNodes=[]),code=400)
    assert '1000' in limit['error']['message'] and lab.sql("SELECT count(*) FROM quality_batches")==before
    for endpoint in ('/replays','/repairs'):
        r=lab.call('GET',endpoint+'?agentId='+lab.agent+'&selection=1&q='+target)
        assert [x['candidateId'] for x in r['items']]==[target]
    detail=lab.call('GET',url)
    assert detail['exposureTotal']==201 and len(detail['exposures'])==200
    extra=lab.call('GET',url+'?beforeExposureId='+detail['nextExposureId'])
    assert len(extra['exposures'])==1 and not extra.get('nextExposureId')
    user,op=detail['recommendation']['metrics'][:2]
    assert user['pendingOperations']==op['pendingOperations']==1 and op['aSamples']==1
    assert user['aSamples']==0, '还有待确认，不能将同一用户统计为全部办结'
    # 第二笔补回失败回执后，操作口径为一成一败；用户口径只有一人且没有全部成功。
    lab.edit("UPDATE quality_outcomes SET state='failed',doc=json_set(doc,'$.status','failed') WHERE id=?",(pending_id,))
    after=lab.call('GET',url)['recommendation']
    user,op=after['metrics'][:2]
    assert user['pendingOperations']==op['pendingOperations']==0
    assert user['aSamples']==1 and user['a']==0 and op['aSamples']==2 and op['a']==50
    assert user['bSamples']==1 and user['b']==100 and user['improvementBps'] is None
    assert user['decision']=='observe' and '相对改善缺少有效对照分母' in user['reasons']
    samples=lab.call('GET','/requests?agentId='+lab.agent+'&selection=1&trafficSource=online&q=deep-picker')
    assert len(samples['items'])==2 and all('visitedNodes' in r for r in samples['items'])


def run():
    for test in (mixed_receipts,two_paths,promotion,scale):
        with Lab() as lab:
            test(lab)
            print(test.__name__,'通过',flush=True)
    return dict(perAction=True,paths=2,promotionExclusion=True,exposures=201,requests=1001)

if __name__=='__main__':
    run()

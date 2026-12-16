"""阶段决策边界。只在一次性 Lab 中写入合成曝光，审批和停流走真实接口。"""
import json
import sqlite3
import time
from contextlib import closing
from quality_support import Lab, uid
from quality_us2 import publish, policy
from quality_us3 import inject_call, event
from runtime_support import await_value
from quality_us4 import CHANGES, create as repair, until
from quality_us7 import approve, effect, create, upstream


def must_gate(lab):
    publish(lab)
    policy(lab, repairMode='auto', gates=[dict(itemId='refund', mode='must')])
    lab.model.answers['回归评测']={'scores':[dict(itemId='refund',status='pass',reason='隔离通过')]}
    run=lab.turn(session=uid())['runId']
    lab.wait(run)
    request=repair(lab,CHANGES[1],cases=[dict(runId=run)])
    task=until(lab,'/repairs/'+request['repairId'],{'completed'})
    gate=lab.call('GET','/gates/'+task['gateId'])
    assert gate['decision']=='pass' and gate['checks'][0]['mode']=='must',gate['checks']
    return gate


def trial(lab,gate,metrics):
    experiment=lab.call('POST',f'/agents/{lab.agent}/experiments',dict(
        routingMode='user_hash',baselineReleaseId=lab.release,candidateId=gate['candidateId'],gateId=gate['gateId'],
        stages=[dict(targetBps=100,metrics=metrics),dict(targetBps=2000)]))['experimentId']
    approval=approve(lab,experiment)
    return experiment,approval['stageId']


def insert(lab,gate,exp,stage,arm,proof=True,failed=False,user=None,random=False,status='succeeded'):
    now=int(time.time()*1000)
    run,session,inspection=uid(),uid(),uid()
    release=lab.release if arm=='A' else gate['releaseId']
    with closing(sqlite3.connect(lab.rt.dir/'workflows.sqlite3')) as c:
        def put(table,key,parent,state,**values):
            row=dict(id=key,agentId=lab.agent,parentId=parent,status=state,**values)
            c.execute(f"INSERT INTO quality_{table}(id,agent_id,parent_id,state,revision,created_ms,updated_ms,doc) VALUES(?,?,?,?,1,?,?,?)",
                      (key,lab.agent,parent,state,now,now,json.dumps(row)))
        put('requests',run,session,status,runId=run,trafficSource='online',trafficPurpose='acceptance',releaseId=release,turnId=uid())
        put('exposures',run,exp,'executed',runId=run,arm=arm,releaseId=release,stageId=stage,
            sessionKey=session,subjectHash=user or uid(),experimentId=exp)
        put('inspections',inspection,session,'completed',reasons=['random' if random else 'risk'])
        put('inspection_turns',run,inspection,'checked',passedItems={'refund':[dict(runId=run,turnId=run,message='input')]} if proof else {})
        if failed:
            put('findings',uid(),inspection,'fail',runId=run,itemId='refund',issueKey=uid())
        c.commit()
    return run


def stop(lab,exp):
    path='/experiments/'+exp
    state=lab.call('GET',path)
    closed=lab.call('POST',path+'/stop',dict(expectedRevision=state['revision'],reason='隔离用例结束'))
    assert closed['activeBps']==0


def rejected(lab,exp):
    path='/experiments/'+exp
    before=lab.call('GET',path)
    command=dict(stageId=before['nextStageId'],expectedRevision=before['revision'],targetBps=before['targetBps'],
                 fromBps=before['activeBps'],reportDigest=before['reportDigest'])
    error=lab.call('POST',path+'/approvals',command,code=409)['error']
    assert error['code']=='GATE_BLOCKED',error
    after=lab.call('GET',path)
    assert after['activeBps']==100 and after['revision']==before['revision'] and not after['pendingApproval']
    return error['message']


def reports(lab,exp):
    return lab.call('GET','/experiments/'+exp)['recommendation']


def guard_matrix(lab):
    gate=must_gate(lab)
    business=dict(metricId='refund',itemId='refund',sampleUnit='user')
    success=dict(metricId='successRate',sampleUnit='user')
    check=f'/agents/{lab.agent}/stage-checks'
    def preview(*metrics):
        return lab.call('POST',check,dict(routingMode='user_hash',stages=[dict(targetBps=100,metrics=metrics)]))
    assert preview(dict(success,minCoverageBps=0))['errors']
    assert preview(dict(business,direction='lower'))['errors']
    assert not preview(dict(success,absoluteLimit=0,maxRegressionBps=10000))['effectiveStages'][0]['hasDecisionThreshold']
    assert preview(dict(success,maxRegressionBps=0))['effectiveStages'][0]['hasDecisionThreshold']
    exp,stage=trial(lab,gate,[business,success])
    # 旧阶段未记录必过项列表，从原离线报告恢复。保留冻结条件，不篡改真实实验。
    lab.edit("UPDATE quality_stages SET doc=json_remove(doc,'$.requiredItemIds','$.hasDecisionThreshold') WHERE id=?",(stage,))
    assert reports(lab,exp)['decision']=='observe'
    for arm in 'AB':
        insert(lab,gate,exp,stage,arm)
    result=reports(lab,exp)
    assert not result['hasDecisionThreshold'] and result['decision']=='observe'
    assert [m['metricRole'] for m in result['metrics']]==['must','display']
    assert all(m['decision']!='recommend' for m in result['metrics'])
    insert(lab,gate,exp,stage,'B',proof=False,failed=True,status='failed')
    assert reports(lab,exp)['decision']=='observe'
    assert '人工停流' in rejected(lab,exp)
    policy(lab,stageDefaults=[dict(success,absoluteLimit=95)])
    assert reports(lab,exp)['decision']=='observe'
    stop(lab,exp)
    policy(lab,stageDefaults=[])
    # 原复现的零分候选，包括业务退化、两项退化和显式零退化上限。
    for bad_request,guard in ((False,False),(True,False),(False,True)):
        limits={'maxRegressionBps':0} if guard else {}
        exp,stage=trial(lab,gate,[dict(business,**limits),dict(success,**limits)])
        insert(lab,gate,exp,stage,'A')
        insert(lab,gate,exp,stage,'B',proof=False,failed=True,status='failed' if bad_request else 'succeeded')
        result=reports(lab,exp)
        assert [m['a'] for m in result['metrics']]==[100,100]
        assert [m['b'] for m in result['metrics']]==[0,0 if bad_request else 100]
        assert result['decision']==('hold' if guard else 'observe')
        rejected(lab,exp)
        stop(lab,exp)
    # 只显式配置成功率也不得漏过必过业务项，且展示项样本数不干扰决策。
    exp,stage=trial(lab,gate,[dict(success,absoluteLimit=95),dict(metricId='latencyMs',minSamplesPerArm=500)])
    for arm in 'AB':insert(lab,gate,exp,stage,arm)
    passed=reports(lab,exp)
    assert passed['decision']=='recommend' and passed['missingSamples']==0
    assert passed['metrics'][-1]['implicit'] and passed['metrics'][1]['metricRole']=='display'
    insert(lab,gate,exp,stage,'B',failed=True)
    result=reports(lab,exp)
    assert result['decision']=='hold' and '必过项' in result['reason'],result['metrics']
    rejected(lab,exp)
    stop(lab,exp)
    # 自定义的宽松退化上限不能覆盖必过项。B 的 50% 低于 A 的 100%，仍需暂缓。
    exp,stage=trial(lab,gate,[dict(business,absoluteLimit=40,maxRegressionBps=6000)])
    for arm in 'AB':insert(lab,gate,exp,stage,arm)
    insert(lab,gate,exp,stage,'B',failed=True)
    assert reports(lab,exp)['decision']=='hold'
    stop(lab,exp)
    # 仅风险样本且证据不完整，显式下调覆盖率也不能推荐。
    exp,stage=trial(lab,gate,[dict(business,absoluteLimit=95,minCoverageBps=5000)])
    for arm in 'AB':
        insert(lab,gate,exp,stage,arm)
        insert(lab,gate,exp,stage,arm,proof=False)
    result=reports(lab,exp)
    assert result['decision']=='observe' and '随机深检' in result['reason']
    assert result['metrics'][0]['aCoverage']==result['metrics'][0]['bCoverage']==50
    for arm in 'AB':insert(lab,gate,exp,stage,arm,random=True)
    assert reports(lab,exp)['decision']=='recommend'
    for _ in range(2):insert(lab,gate,exp,stage,'B',proof=False)
    result=reports(lab,exp)
    assert result['decision']=='observe' and 'B 组证据覆盖率不足' in result['reason']
    stop(lab,exp)
    # 同一身份同时出现在两组时，不把一个人算成两组独立样本。
    exp,stage=trial(lab,gate,[dict(success,maxRegressionBps=0)])
    for arm in 'AB':insert(lab,gate,exp,stage,arm,user='both')
    result=reports(lab,exp)
    assert result['decision']=='observe' and '重复用户' in result['reason']
    stop(lab,exp)
    # 同一用户多轮不膨胀，时间和样本缺口独立可见。
    exp,stage=trial(lab,gate,[dict(business,maxRegressionBps=0,minSamplesPerArm=2,minObservationSec=3600)])
    for arm in 'AB':
        for _ in range(2):insert(lab,gate,exp,stage,arm,user=arm)
    result=reports(lab,exp)
    assert result['decision']=='observe' and result['missingSamples']==2 and result['remainingSec']>0
    rejected(lab,exp)
    stop(lab,exp)


def after_approval(lab):
    exp,_=create(lab,stages=[dict(targetBps=100,metrics=[dict(metricId='successRate',absoluteLimit=95)]),dict(targetBps=2000)])
    effect(lab,exp,approve(lab,exp),1)
    for arm in 'AB':
        lab.wait(lab.turn(session=uid(),**upstream(exp,arm))['runId'])
    pending=approve(lab,exp)
    # 条件仍然达标，但审批时报告摘要已变，迟到的上游切流回执不得生效。
    lab.wait(lab.turn(session=uid(),**upstream(exp,'B'))['runId'])
    data=dict(eventId=uid(),effectId=pending['effectId'],stageId=pending['stageId'],targetBps=2000,sourceRevision=2)
    notice=lab.call('POST',f'/experiments/{exp}/effects',data,source=True)
    assert not notice['applied'] and notice['reason']=='stale_report'
    now=lab.call('GET','/experiments/'+exp)
    assert now['activeBps']==100 and now['status']=='active' and not now['pendingApproval']
    assert now['recommendation']['decision']=='recommend'
    effect(lab,exp,approve(lab,exp),3)
    assert lab.call('GET','/experiments/'+exp)['activeBps']==2000


def late_risk(lab):
    # 先收到两笔成功，再启用风险规则并预读。旧操作按它当时的策略修正，下一个受信请求必须看到修订后的旧证据。
    metric=dict(metricId='resolutionRate',actionType='refund',sampleUnit='operation',absoluteLimit=95)
    exp,_=create(lab,stages=[dict(targetBps=100,metrics=[metric]),dict(targetBps=500)])
    effect(lab,exp,approve(lab,exp),1)
    policy(lab,repairMode='confirm',outcomeMappings=[dict(actionType='refund',targetId='fixture-refund',
        operationIdPath='operationId',statusPath='status',allowedSources=['node','callback'],
        statusMap={'accepted':'pending','credited':'succeeded','refused':'failed'})])
    path='/experiments/'+exp
    callback=f'/agents/{lab.agent}/outcome-events'
    def sample():
        turn=lab.turn(session=uid(),**upstream(exp,'B'))
        lab.wait(turn['runId'])
        return turn
    early=sample()
    for key in ('early-1','early-2'):
        inject_call(lab,early,key)
        lab.call('POST',callback,event(key,'credited',2),source=True)
    await_value(lambda:reports(lab,exp)['metrics'][0],lambda m:m['b']==100 and m['bSamples']==2)
    policy(lab,riskRules=[dict(itemId='refund',evidenceType='metric',action='rollback',
                condition=dict(field='resolutionRate',operator='lt',value=75,minCount=2,windowSec=3600))])
    warm=sample()
    await_value(lambda:lab.sql('SELECT count(*) FROM quality_inspection_turns WHERE id=?',(warm['runId'],)),lambda rows:rows[0][0]==1)
    assert lab.call('GET',path)['status']=='active'
    corrected=event('early-2','refused',3)
    lab.call('POST',callback,corrected,source=True)
    assert lab.call('POST',callback,corrected,source=True)['duplicate']
    assert reports(lab,exp)['metrics'][0]['b']==50
    latest=sample()
    stopped=await_value(lambda:lab.call('GET',path),lambda state:state['status']=='rolled_back')
    assert stopped['rollback']['runId']==latest['runId'] and stopped['postRollbackExposures']==0
    rows=lab.call('GET',f"/outcomes?agentId={lab.agent}&runId={early['runId']}")['items']
    assert sorted(r['status'] for r in rows)==['failed','succeeded']


def run():
    for case in (guard_matrix,after_approval,late_risk):
        with Lab() as lab:
            case(lab)
            print(case.__name__,'通过',flush=True)
    return dict(unbounded='observe',mustRegression='hold',partialCoverage='observe',staleEffect=False,correctedOutcome='rolled_back')


if __name__=='__main__':
    print(json.dumps(run()))

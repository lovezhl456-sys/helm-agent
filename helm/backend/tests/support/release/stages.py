"""强制准入、实验初始状态与人工停流的共同步骤。"""
from tests.support.identity import uid
from tests.support.quality.standards import publish, policy
from tests.support.quality.repairs import CHANGES, create as repair, until
from tests.support.quality.experiments import approve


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

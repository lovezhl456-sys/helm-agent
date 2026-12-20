"""准备两次晋升、观察会话风险与全量放行申请。"""
from tests.support.identity import uid
from tests.support.quality.standards import policy, publish, end
from tests.support.quality.repairs import CHANGES, create, until
from tests.support.quality.experiments import approve, effect, upstream


def state(lab, exp):
    return lab.call('GET', '/experiments/' + exp)


def stable(lab):
    return lab.call('GET', f'/agents/{lab.agent}/releases')['stableReleaseId']


def serve(lab, message='退款', **options):
    turn = lab.turn(message, session=uid(), **options)
    assert lab.wait(turn['runId'])['request']['status'] == 'succeeded'
    return turn


def trial(lab, title, bps, *, activate=True, local=False):
    turn = serve(lab)
    patch = dict(CHANGES[1], after=title)
    task = create(lab, patch, cases=[dict(runId=turn['runId'])])
    done = until(lab, '/repairs/' + task['repairId'], {'completed'})
    report = until(lab, '/replays/' + done['batchIds'][0], {'completed'})
    gate = lab.call('GET', '/gates/' + report['gateId'])
    assert gate['decision'] == 'pass' and not gate['stale']
    stages = [dict(targetBps=bps, metrics=[dict(metricId='successRate', absoluteLimit=95)])]
    if bps < 10000:
        stages.append(dict(targetBps=10000))
    body = dict(routingMode='user_hash' if local else 'upstream', gateId=report['gateId'],
                baselineReleaseId=lab.release, candidateId=done['candidateId'], stages=stages)
    exp = lab.call('POST', f'/agents/{lab.agent}/experiments', body)['experimentId']
    assert state(lab, exp)['activeBps'] == 0
    if activate:
        approved = approve(lab, exp)
        if not local:
            assert state(lab, exp)['activeBps'] == 0
            effect(lab, exp, approved, 1)
        assert state(lab, exp)['activeBps'] == bps
    return exp, gate['releaseId']


def prepare(lab, *, activate=True, local=False):
    publish(lab)
    policy(lab, repairMode='auto', gates=[dict(itemId='refund', mode='observe')])
    lab.model.answers['回归评测'] = dict(scores=[dict(itemId='refund', status='pass', reason='已核验')])
    lab.model.answers['会话深检'] = dict(findings=[])
    original = lab.release
    first, middle = trial(lab, '第一代，按原始凭证答复', 10000, local=local)
    assert stable(lab) == middle
    lab.release = middle
    second, last = trial(lab, '第二代，汇总回执', 100, activate=activate)
    assert stable(lab) == middle and len({original, middle, last}) == 3
    return original, middle, last, first, second


def arm_risk(lab):
    policy(lab, repairMode='confirm', riskRules=[dict(itemId='refund', evidenceType='rule',
           action='rollback', condition=dict(keyword='严重退款风险'))])


def check_risk(lab, release, *, applies=True, **options):
    turn = serve(lab, '严重退款风险', **options)
    assert turn['releaseId'] == release
    receipt = dict(eventId=uid(), lastTurnId=turn['turnId'])
    result = lab.call('POST', end(lab, turn), receipt, source=True)
    lab.call('POST', end(lab, turn), receipt, source=True)
    detail = lab.call('GET', '/inspections/' + result['inspectionId'])
    actions = detail['findings'][0]['actionRecords']
    assert len(actions) == 1 and actions[0]['applied'] == applies, actions
    return turn, actions[0]


def pending_full(lab, exp):
    for arm in 'AB':
        assert serve(lab, **upstream(exp, arm))['assignment']['arm'] == arm
    assert state(lab, exp)['recommendation']['actualGroups'] == dict(A=1, B=1)
    approved = approve(lab, exp)
    pending = state(lab, exp)
    assert pending['status'] == 'pending_effect' and pending['activeBps'] == 100
    return approved

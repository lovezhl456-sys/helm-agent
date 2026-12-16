"""R08/R13 升稳后的监测、下一代基线风险和旧审批。只允许独立 Lab 与测试 MySQL。"""
import argparse
from contextlib import nullcontext
from uuid import UUID
from mysql_support import temporary_mysql, dbsql
from quality_support import Lab, stamp, uid
from quality_us2 import policy, publish, end
from quality_us4 import CHANGES, create, until
from quality_us7 import approve, effect, upstream
from quality_stage_safety import stop
from quality_review_knowledge import asset, edit, impact, library, published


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


def late(lab, exp, approval, original):
    prior = state(lab, exp)
    assert prior['activeBps'] == 0 and not prior['pendingApproval']
    assert any(x['approvalId'] == approval['approvalId'] and x['status'] == 'invalidated' for x in prior['approvals'])
    receipt = dict(eventId=uid(), effectId=approval['effectId'], stageId=approval['stageId'],
                   sourceRevision=2, targetBps=approval['targetBps'], occurredAt=stamp())
    result = lab.call('POST', f'/experiments/{exp}/effects', receipt, source=True)
    assert not result['applied'] and state(lab, exp)['activeBps'] == 0
    lab.call('POST', '/approvals/' + approval['approvalId'] + '/decisions',
             dict(decision='approve', reason='过期决定不能再次生效', expectedRevision=approval['revision'],
                  experimentRevision=prior['revision']), code=409)
    assert stable(lab) == original and serve(lab, **upstream(exp, 'B', 2))['releaseId'] == original


def manual(lab):
    """最初的反例。停掉第二代的 1% 后，第一代稳定版还需继续被监测。"""
    a, b, _, first, second = prepare(lab)
    stop(lab, second)
    arm_risk(lab)
    turn, action = check_risk(lab, b)
    assert turn['assignment']['monitoringOnly'] and action['experimentId'] == first
    assert state(lab, first)['status'] == 'rolled_back' and stable(lab) == a
    assert serve(lab)['releaseId'] == a


def baseline(lab):
    """第二代的 A 组是第一代的稳定版本。先封停两代，再恢复原版。"""
    a, b, _, first, second = prepare(lab, local=True)
    pending = pending_full(lab, second)
    arm_risk(lab)
    turn, action = check_risk(lab, b, **upstream(second, 'A'))
    assert turn['assignment']['arm'] == 'A' and action['experimentId'] == first
    for exp in [first, second]:
        data = state(lab, exp)
        assert data['status'] == 'rolled_back' and data['activeBps'] == 0
        assert data['rollback']['stableReleaseId'] == a and data['rollback']['riskExperimentId'] == first
    late(lab, second, pending, a)


def promote(lab):
    a, b, c, first, second = prepare(lab)
    effect(lab, second, pending_full(lab, second), 2)
    assert stable(lab) == c
    arm_risk(lab)
    check_risk(lab, c)
    assert stable(lab) == b and state(lab, second)['status'] == 'rolled_back'
    lab.rt.end()
    lab.rt.start()
    turn, action = check_risk(lab, b)
    assert turn['assignment']['monitoringOnly'] and action['experimentId'] == first and stable(lab) == a


def pending(lab):
    a, b, _, first, second = prepare(lab, activate=False)
    approved = approve(lab, second)
    arm_risk(lab)
    check_risk(lab, b)
    assert state(lab, second)['status'] == 'invalidated' and state(lab, first)['status'] == 'rolled_back'
    late(lab, second, approved, a)


def candidate(lab):
    """仅新候选出错时，恢复第一代稳定版，不误停基线。"""
    a, b, c, first, second = prepare(lab)
    arm_risk(lab)
    check_risk(lab, c, **upstream(second, 'B'))
    assert stable(lab) == b and state(lab, second)['status'] == 'rolled_back'
    assert state(lab, first)['status'] == 'completed'
    check_risk(lab, b)
    assert stable(lab) == a


def delayed(lab):
    """旧版深检在另一版本升稳后才返回，不能按历史归属直接撤销最新稳定版。"""
    _, b, c, first, second = prepare(lab)
    policy(lab, repairMode='confirm', inspection=dict(idleSec=600, sampleBps=10000),
           riskRules=[dict(itemId='refund', evidenceType='model', action='rollback')])
    approved = pending_full(lab, second)
    old = next(row for row in state(lab, second)['exposures'] if row['arm'] == 'A')
    assert old['releaseId'] == b
    effect(lab, second, approved, 2)
    assert stable(lab) == c
    lab.model.answers['会话深检'] = dict(findings=[dict(itemId='refund', runId=old['runId'],
        turnId=old['turnId'], status='fail', evidence=[dict(message='input')], reason='延迟送达的历史问题')])
    receipt = lab.call('POST', end(lab, old), dict(eventId=uid(), lastTurnId=old['turnId']), source=True)
    detail = until(lab, '/inspections/' + receipt['inspectionId'], {'completed'})
    record = detail['findings'][0]['actionRecords'][0]
    assert record['experimentId'] == first and record['action'] == 'rollback' and not record['applied']
    assert stable(lab) == c and state(lab, second)['status'] == 'completed'


def metric(lab):
    a, b, _, first, second = prepare(lab)
    policy(lab, repairMode='confirm', riskRules=[dict(itemId='refund', evidenceType='metric', action='rollback',
           condition=dict(field='latencyMs', operator='gt', value=1, minCount=1, windowSec=60))])
    lab.model.delay = .05
    turn = serve(lab)
    assert turn['assignment']['arm'] == 'excluded' and turn['releaseId'] == b
    lab.call('POST', end(lab, turn), dict(eventId=uid(), lastTurnId=turn['turnId']), source=True)
    assert stable(lab) == a and state(lab, first)['status'] == state(lab, second)['status'] == 'rolled_back'


def legacy(lab):
    """构造旧数据库已丢失独立升稳指针和已应用回执的两种状态，未核实版本不能获得自动回滚权限。"""
    a, b, _, first, second = prepare(lab)
    assert lab.rt.port not in (8080, 18080)
    receipt = state(lab, first)['approvals'][0]['approvalId']
    assert all(str(UUID(v)) == v for v in (lab.agent, receipt))

    def update(sql):
        if getattr(lab.rt, 'mydb', None):
            assert lab.rt.mydb.startswith('qa_')
            dbsql(sql, lab.rt.mydb)
        else:
            lab.edit(sql)

    update(f"UPDATE quality_experiments SET doc=json_remove(doc,'$.baselinePromotionExperimentId') WHERE id='{second}'")
    update(f"UPDATE quality_bindings SET doc=json_remove(doc,'$.stablePromotionExperimentId') WHERE id='{lab.agent}'")
    old = serve(lab, **upstream(second, 'A'))
    assert old['releaseId'] == b and old['assignment']['stablePromotionExperimentId'] == first
    assert state(lab, second)['activeBps'] == 100
    stop(lab, second)
    update("UPDATE quality_bindings SET doc=json_remove(doc,'$.stablePromotionExperimentId','$.experimentId') "
           f"WHERE id='{lab.agent}'")
    assert serve(lab)['assignment']['experimentId'] == first
    update(f"UPDATE quality_approvals SET doc=json_remove(doc,'$.reportDigest') WHERE id='{receipt}'")
    arm_risk(lab)
    turn, _ = check_risk(lab, b, applies=False)
    assert not turn['assignment'] and stable(lab) == b != a


def shared(lab):
    lib, route, chunk = library(lab, '多代共用', '原始时效')
    other = lab.new_agent(dict(libraries=[lib]))
    other_release = lab.register(other)
    lab.agent = other
    publish(lab)
    home = lab.agent = lab.new_agent(dict(libraries=[lib]))
    lab.release = lab.register(home)
    a, b, c, first, second = prepare(lab)
    _, path, check = impact(lab, create(lab, edit(lib, chunk, '联合验收后的新时效')))
    assert check['canPublish'] and {x['releaseId'] for x in check['references']} == {a, b, c, other_release}
    assert len(check['batchIds']) == 4
    published(lab, path, dict(check, batchIds=check['batchIds'][1:]), 409)
    published(lab, path, check)
    assert state(lab, second)['gate']['stale']
    arm_risk(lab)
    check_risk(lab, b, **upstream(second, 'A'))
    assert stable(lab) == a
    assert asset(lab, 'GET', route)['chunks'][0]['answer'] == '联合验收后的新时效'
    for agent, release in [(other, other_release), (home, a)]:
        t = serve(lab, agentId=agent)
        assert t['releaseId'] == release
        calls = lab.wait(t['runId'])['calls']
        assert any(hit['text'] == '联合验收后的新时效' for call in calls if call['type'] == 'knowledge'
                   for hit in call['result']['hits'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mysql', action='store_true')
    parser.add_argument('cases', nargs='*')
    args = parser.parse_args()
    checks = {case.__name__: case for case in [manual, baseline, promote, pending, metric, legacy, shared, candidate, delayed]}
    with temporary_mysql() if args.mysql else nullcontext():
        for name in args.cases or checks:
            with Lab() as fixture:
                assert fixture.rt.port not in (8080, 18080)
                checks[name](fixture)
            print('通过', name, 'MySQL' if args.mysql else 'SQLite', flush=True)

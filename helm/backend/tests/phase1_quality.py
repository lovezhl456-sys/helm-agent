"""阶段一质量回归。只使用 Lab 自建服务、合成会话、回环查单和独立测试库。

python3 -B tests/phase1_quality.py [--mysql] [--browser] [metrics|scores|proof|scope|knowledge ...]
"""
import argparse
from contextlib import nullcontext
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import threading
from uuid import UUID

from mysql_support import dbsql, temporary_mysql
from quality_aftercare_matrix import orders, provision, outcomes
from quality_stage_safety import rejected, reports, stop
from quality_support import Lab, stamp, uid
from quality_us2 import policy, publish, end
from quality_us4 import CHANGES, create as repair, until
from quality_us6 import qualified
from quality_us7 import approve, effect, upstream, create
from runtime_support import await_value


def replace_field(lab, table, key, field, value):
    """仅为临时库构造旧版快照、过期审批或不同来源的历史样本。"""
    assert table in {'stages', 'batches', 'requests', 'calls', 'gates'}
    assert field in {'metrics', 'gateId', 'trafficPurpose', 'result', 'decisionPurpose', 'cases'}
    assert lab.rt.port not in (8080, 18080) and str(UUID(key)) == key
    body = json.dumps(value, ensure_ascii=False)
    if getattr(lab.rt, 'mydb', None):
        assert lab.rt.mydb.startswith('qa_')
        dbsql(f"UPDATE quality_{table} SET doc=JSON_SET(doc,'$.{field}',"
              f"CAST(CONVERT(0x{body.encode().hex()} USING utf8mb4) AS JSON)) WHERE id='{key}'", lab.rt.mydb)
    else:
        lab.edit(f"UPDATE quality_{table} SET doc=json_set(doc,'$.{field}',json(?)) WHERE id=?", (body, key))


def plan(lab, gate, metrics):
    return dict(candidateId=gate['candidateId'], gateId=gate['gateId'], baselineReleaseId=lab.release,
                routingMode='upstream', upstreamCapabilities={'unitId': True},
                stages=[dict(targetBps=100, metrics=metrics), dict(targetBps=2000)])


def launch(lab, payload):
    exp = lab.call('POST', f'/agents/{lab.agent}/experiments', payload)['experimentId']
    effect(lab, exp, approve(lab, exp), 1)
    return exp


def submit(lab, exp, code=201):
    path = '/experiments/' + exp
    data = lab.call('GET', path)
    return lab.call('POST', path + '/approvals', dict(stageId=data['nextStageId'],
                    expectedRevision=data['revision'], targetBps=data['targetBps'],
                    fromBps=data['activeBps'], reportDigest=data['reportDigest']), code=code)


def metrics(lab):
    """R03 同一条件同时验证表单所用预检、保存、实时取数、提审和旧阶段读回。"""
    publish(lab)
    base = f'/agents/{lab.agent}'
    definitions = lab.call('GET', base + '/policy')['metricDefinitions']
    assert len(definitions) == 10 and definitions['latencyMs']['measure'] == 'ms'
    request = ['successRate', 'errorRate', 'failureRate', 'latencyMs']
    business = ['resolutionRate', 'resolvedRate', 'businessSuccessRate', 'complaintRate', 'transferRate']

    def preview(rule):
        body = dict(routingMode='upstream', upstreamCapabilities={'unitId': True},
                    stages=[dict(targetBps=100, metrics=[rule])])
        return lab.call('POST', base + '/stage-checks', body)['errors']

    for unit in ['request', 'session', 'user', 'operation']:
        for key in request + business + ['passRate', 'refund']:
            rule = dict(metricId=key, sampleUnit=unit, absoluteLimit=30)
            good = unit != 'operation' or key in business
            assert bool(preview(rule)) != good, (key, unit, good)
            if key in definitions:
                assert (unit in definitions[key]['units']) == good

    invalid = [dict(metricId=key, **option) for key in request
               for option in [dict(actionType='refund'), dict(itemId='refund'), dict(sampleUnit='operation')]]
    invalid.extend([dict(metricId='passRate', actionType='refund'),
                    dict(metricId='resolutionRate', itemId='refund'),
                    dict(metricId='refund', actionType='refund', itemId='refund'),
                    dict(metricId='latencyMs', direction='higher')])
    cfg = lab.call('GET', base + '/policy')
    for row in invalid:
        assert preview(row), row
        lab.call('PUT', base + '/policy', dict(expectedRevision=cfg['revision'],
                 sections={'stageDefaults': [row]}), code=400)
    assert lab.call('GET', base + '/policy')['revision'] == cfg['revision']
    policy(lab, stageDefaults=[dict(metricId='businessSuccessRate', actionType='refund')])
    assert preview(dict(metricId='businessSuccessRate', itemId='refund'))
    policy(lab, stageDefaults=[])

    with orders() as (url, reads):
        _, _, prior, *_ = provision(lab, url)
        stop(lab, prior)
        gate = qualified(lab)
        base = f'/agents/{lab.agent}'
        for extra in [dict(sampleUnit='operation'), dict(actionType='refund')]:
            payload = plan(lab, gate, [dict(metricId='latencyMs', absoluteLimit=1, **extra)])
            error = lab.call('POST', base + '/experiments', payload, code=422)
            assert error['error']['code'] == 'METRIC_UNAVAILABLE'
        lab.model.delay = .04
        for unit, number in [('request', '6104'), ('session', '6102'), ('user', '6103')]:
            metrics = [dict(metricId=key, sampleUnit=unit, **({'absoluteLimit': 1} if key == 'latencyMs' else {}))
                       for key in request + business[:3]]
            exp = launch(lab, plan(lab, gate, metrics))
            path = '/experiments/' + exp
            policy(lab, riskRules=[dict(itemId='refund', evidenceType='metric', action='rollback',
                   condition=dict(field='errorRate', operator='gt', value=1, minCount=1, windowSec=60))])

            def callback(operation, state, version):
                payload = dict(eventId=uid(), actionType='refund', operationId=operation,
                               sourceVersion=version, occurredAt=stamp(),
                               payload=dict(operationId=operation, response=dict(status=state)))
                endpoint = base + '/outcome-events'
                first = lab.call('POST', endpoint, payload, source=True)
                assert not first['duplicate'] and lab.call('POST', endpoint, payload, source=True)['duplicate']
                return first['status']

            for prefix, arm in zip('DE', 'AB'):
                order = prefix + number
                group = upstream(exp, arm)
                group['upstreamGroup']['unitId'] = 'subject-' + arm
                t = lab.turn(f'查询订单 {order} 的退款进度', session=uid(), **group)
                detail = lab.wait(t['runId'])
                req = detail['request']
                assert req['status'] == 'succeeded' and reads.count(order) == 1
                assert any(c['type'] == 'api' and c['resultSource'] == 'executed' for c in detail['calls'])
                record = await_value(lambda: outcomes(lab, t['runId']), bool)[0]
                operation = record['operationId']
                if record['status'] != 'succeeded':
                    assert callback(operation, 'credited', 2) == 'succeeded'
            actual = req['terminalMs'] - req['acceptedMs']
            assert actual > 1

            def values():
                view = reports(lab, exp)
                assert view['decision'] == 'hold'
                return {m['metricId']: m['b'] for m in view['metrics']}

            first = values()
            assert callback(operation, 'duplicate_refund', 3) == 'failed'
            second = values()
            assert first == dict(second, resolutionRate=100, resolvedRate=100, businessSuccessRate=100)
            assert second['latencyMs'] == actual and second['resolutionRate'] == 0
            assert second['successRate'] == 100 and second['failureRate'] == second['errorRate'] == 0
            rejected(lab, exp)
            if unit == 'request':
                active = lab.call('GET', path)
                stage = active['currentStageId']
                for extra in [dict(sampleUnit='operation'), dict(actionType='refund'), dict(itemId='refund')]:
                    bad = dict(metricId='latencyMs', sampleUnit='request', direction='lower', absoluteLimit=1)
                    bad.update(extra)
                    replace_field(lab, 'stages', stage, 'metrics', [bad])
                    report = reports(lab, exp)
                    assert report['decision'] == 'hold' and report['metricError'] and not report['metrics']
                    assert lab.call('GET', path + '/stages/' + stage + '/metrics')['metricError']
                    assert '人工复核' in rejected(lab, exp)
                current = lab.call('GET', path)
                assert current['metricError'] and current['activeBps'] == 100
                # 错误率不能读取旧阶段的动作成功率，否则一条成功退款就会触发错误率退流。
                replace_field(lab, 'stages', stage, 'metrics', [
                    dict(metricId='errorRate', sampleUnit='operation', direction='lower')])
                lab.model.answers['会话深检'] = dict(findings=[])
                check = lab.turn('查询订单 F7102 的退款进度', session=uid(), **upstream(exp, 'B'))
                assert lab.wait(check['runId'])['request']['status'] == 'succeeded'
                record = await_value(lambda: outcomes(lab, check['runId']), bool)[0]
                assert record['status'] == 'succeeded'
                receipt = lab.call('POST', end(lab, check), dict(eventId=uid(), lastTurnId=check['turnId']), source=True)
                until(lab, '/inspections/' + receipt['inspectionId'], {'completed', 'skipped'})
                assert lab.call('GET', path)['activeBps'] == 100
            stop(lab, exp)
        # 老版本已排定但尚未执行的阶段也不得在升级后首次获批。
        pending = lab.call('POST', base + '/experiments', plan(lab, gate, [dict(metricId='successRate')]))
        replace_field(lab, 'stages', pending['nextStageId'], 'metrics', [
            dict(metricId='errorRate', sampleUnit='operation', direction='lower')])
        assert submit(lab, pending['experimentId'], 409)['error']['code'] == 'GATE_BLOCKED'
        stop(lab, pending['experimentId'])
        # 合法的耗时规则仍可在 B 组超时后自动停流。
        policy(lab, riskRules=[dict(itemId='refund', evidenceType='metric', action='rollback',
               condition=dict(field='latencyMs', operator='gt', value=1, minCount=1, windowSec=60))])
        exp = launch(lab, plan(lab, gate, [dict(metricId='latencyMs', absoluteLimit=1)]))
        slow = lab.turn('查询订单 F7101 的退款进度', session=uid(), **upstream(exp, 'B'))
        trace = lab.wait(slow['runId'])['request']
        assert trace['terminalMs'] - trace['acceptedMs'] > 1
        assert until(lab, '/experiments/' + exp, {'rolled_back'})['activeBps'] == 0


def scores(lab):
    """R04 取同一组样本，逆序输入冲突分数，核对两侧原判、准入与审批快照。"""
    publish(lab)
    policy(lab, repairMode='auto', gates=[dict(itemId='refund', mode='must')])
    rid = lab.turn()['runId']
    lab.wait(rid)
    fail = dict(itemId='refund', status='fail', reason='支付回执无法证明退款')
    good = dict(itemId='refund', status='pass', reason='已经核对退款状态')
    lab.model.answers['回归评测'] = {'scores': [good]}
    rec = repair(lab, CHANGES[1], cases=[dict(runId=rid)])
    task = until(lab, '/repairs/' + rec['repairId'], {'completed'})
    agent_path = f'/agents/{lab.agent}'
    for source, expected, issue in [
        ([fail], 'fail', None), ([good], 'pass', None),
        ([good, fail], 'unknown', 'CONFLICTING_SCORES'), ([fail, good], 'unknown', 'CONFLICTING_SCORES'),
        ([], 'unknown', 'MISSING_SCORE'), ([dict(good, status='ok')], 'unknown', 'INVALID_SCORE'),
        ([dict(good, callIds=[uid()])], 'unknown', 'INVALID_SCORE'),
        ([good, dict(good, itemId='unlisted')], 'unknown', 'UNEXPECTED_ITEM'),
        ([dict(good, status='not_applicable')], 'not_applicable', None),
        ([good, good], 'pass', 'DUPLICATE_SCORE')]:
        lab.model.answers['回归评测'] = {'scores': source}
        batch = lab.call('POST', agent_path + '/replays', dict(candidateId=task['candidateId'],
                         baselineReleaseId=lab.release, cases=[dict(runId=rid)], selectedNodes=[dict(nodePath=['answer'])]))
        path = '/replays/' + batch['batchId']
        view = until(lab, path, {'completed'})
        case = lab.call('GET', path + '/cases/' + view['cases'][0]['caseId'])
        gate = lab.call('GET', '/gates/' + view['gateId'])
        assert gate['scoreDigest'] and gate['decision'] == ('pass' if expected == 'pass' else 'blocked')
        for side in ('candidate', 'baseline'):
            assert len(case[side]['scores']) == 1 and case[side]['scores'][0]['status'] == expected
            if issue:
                anomaly = case[side]['scoreIssues'][0]
                assert anomaly['code'] == issue
                if issue == 'CONFLICTING_SCORES':
                    assert anomaly['observations'] == source and gate['checks'][0]['unknown'] == 1
        if expected != 'pass':
            error = lab.call('POST', agent_path + '/experiments', plan(lab, gate, [dict(metricId='successRate')]), code=409)
            assert error['error']['code'] == 'GATE_BLOCKED'
    exp = lab.call('POST', agent_path + '/experiments', plan(lab, gate, [dict(metricId='successRate')]))
    pending = submit(lab, exp['experimentId'])
    assert pending['status'] == 'pending'
    latest = lab.call('GET', '/experiments/' + exp['experimentId'])
    replace_field(lab, 'batches', batch['batchId'], 'gateId', uid())
    assert lab.call('GET', '/gates/' + gate['gateId'])['stale']
    lab.call('POST', '/approvals/' + pending['approvalId'] + '/decisions',
             dict(expectedRevision=pending['revision'], experimentRevision=latest['revision'],
                  decision='approve', reason='核对旧摘要'), code=409)
    assert lab.call('GET', '/experiments/' + exp['experimentId'])['activeBps'] == 0


def proof(lab):
    """R05 无效、跨轮、矛盾引用不能驱动修复或停流。字段值可以是真实的 false。"""
    exp, gate = create(lab, stages=[dict(targetBps=100, metrics=[dict(metricId='successRate', absoluteLimit=95)]),
                                    dict(targetBps=2000)])
    effect(lab, exp, approve(lab, exp), 1)
    # 旧历史用途不全只阻止扩量，不中断已获批的一档、证据核验或严重风险停流。
    replace_field(lab, 'gates', gate['gateId'], 'decisionPurpose', None)
    replace_field(lab, 'requests', gate['runId'], 'trafficPurpose', None)
    policy(lab, repairMode='auto', inspection=dict(idleSec=600, sampleBps=10000),
           riskRules=[dict(itemId='refund', evidenceType='model', action='rollback')])
    path = '/experiments/' + exp
    assert lab.call('GET', path)['gate']['stale']
    prior = None
    for scenario in ['empty', 'false', 'true', 'space', 'scalar', 'missingNode', 'unknownCall', 'wrongOwner',
                     'outOfRange', 'foreign', 'conflicting', 'double', 'wrongValue', 'verified']:
        turn = lab.turn('核实退款到账凭据', session=uid(), **upstream(exp, 'B'))
        assert turn['assignment']['arm'] == 'B'
        rid = turn['runId']
        trace = lab.wait(rid)
        call = next(c for c in trace['calls'] if c['type'] == 'llm')
        citation = dict(callId=call['callId'], path='result.refunded', value=False)
        if scenario in {'wrongValue', 'verified'}:
            replace_field(lab, 'calls', call['id'], 'result', dict(refunded=False))
        evidence = {
            'empty': [], 'false': False, 'true': True, 'space': '  ', 'scalar': ['疑似已到账'],
            'missingNode': [{'nodeId': uid()}], 'unknownCall': [{'callId': uid()}],
            'wrongOwner': [{'callId': call['callId']}],
            'outOfRange': [dict(message='output', index=99)],
            'foreign': [dict(runId=prior, message='input')],
            'conflicting': [dict(turnId=uid(), nodeId='answer')],
            'double': [dict(message='input')],
            'wrongValue': [dict(citation, value=True)], 'verified': [citation]
        }[scenario]
        finding = dict(itemId='refund', runId=rid, turnId=turn['turnId'], status='fail',
                       reason='核对本轮证据', evidence=evidence)
        if scenario == 'wrongOwner':
            finding['nodeId'] = next(s['nodeId'] for s in trace['steps'] if s['nodeId'] != call['nodeId'])
        result = dict(findings=[finding, finding])
        if scenario == 'double':
            result['scores'] = [dict(itemId='refund', runId=rid, status='pass', evidence=[dict(message='input')])]
        lab.model.answers['会话深检'] = result
        receipt = dict(eventId=uid(), lastTurnId=turn['turnId'])
        inspected = lab.call('POST', end(lab, turn), receipt, source=True)
        lab.call('POST', end(lab, turn), receipt, source=True)
        detail = until(lab, '/inspections/' + inspected['inspectionId'], {'completed'})
        assert len(detail['findings']) == 1 and detail['deepCount'] == 1
        issue = detail['findings'][0]
        assert len(issue['actionRecords']) == 1
        trial = lab.call('GET', path)
        if scenario == 'verified':
            assert issue['status'] == 'fail' and issue['action'] == 'rollback'
            assert issue['evidenceRefs'][0]['callId'] == call['callId']
            assert trial['status'] == 'rolled_back' and trial['activeBps'] == 0
        else:
            assert issue['status'] == 'unknown' and issue['action'] == 'review', (scenario, issue)
            assert not detail['repairIds'] and not issue['evidenceRefs'] and detail['evidenceGap']
            assert trial['status'] == 'active' and trial['activeBps'] == 100
            assert not detail['turns'][0]['check'].get('passedItems')
        prior = rid


def scope(lab):
    """R13 在同一临时库先验证独立验收模拟，再关闭开关并保留一组已标注的历史业务样本。"""
    exp, gate = create(lab, stages=[dict(targetBps=100, metrics=[dict(metricId='successRate',
                    sampleUnit='request', absoluteLimit=95)]), dict(targetBps=2000)])
    effect(lab, exp, approve(lab, exp), 1)
    path = '/experiments/' + exp

    def summary():
        code, ops = lab.rt.api('GET', '/operations')
        assert code == 200
        code, view = lab.rt.api('GET', f'/overview?agentId={lab.agent}&from=1&to=253402300799999')
        assert code == 200
        return ops['lastDay'], view, lab.call('GET', path)

    runs = []
    for arm in 'AB':
        t = lab.turn('试验数据', session=uid(), **upstream(exp, arm))
        lab.wait(t['runId'])
        runs.append(t['runId'])
    ops, overview, trial = summary()
    assert ops['business'] == 0 and ops['acceptance'] == 3 and ops['exposures'] == 2
    assert overview['traffic']['decisionPurpose'] == trial['trafficPurpose'] == 'acceptance'
    assert trial['recommendation']['decision'] == 'recommend'

    # 旧版有验收曝光。新服务默认只认已标注的业务请求，原历史不改写。
    # 旧版审批没有样本用途字段。构造该历史形状，确认升级不使活动实验失效。
    old_cases = lab.call('GET', '/replays/' + gate['batchId'])['cases']
    for case in old_cases:
        case.pop('trafficPurpose')
    lab.rt.end()
    replace_field(lab, 'batches', gate['batchId'], 'cases', old_cases)
    replace_field(lab, 'gates', gate['gateId'], 'decisionPurpose', None)
    lab.rt.extra_env.pop('MODEL_UI_TEST_DECISIONS')
    cfg = json.loads(lab.rt.extra_env['MODEL_UI_QUALITY_SOURCES'])
    for tag in ['shadow', 'unspecified']:
        cfg[tag] = dict(cfg['fixture'], trafficPurpose=tag)
    lab.rt.extra_env['MODEL_UI_QUALITY_SOURCES'] = json.dumps(cfg)
    lab.rt.start()
    ops, overview, trial = summary()
    assert ops['business'] == 0 and ops['acceptance'] == 3 and ops['exposures'] == 0
    assert overview['requests']['total'] == trial['exposureTotal'] == 0
    assert trial['gate']['stale'] and '未标注' in trial['gate']['sourceNotice'] and trial['canStop']
    assert trial['activeBps'] == 100 and trial['status'] == 'active'
    assert not any(trial['assignmentStats'].values())
    assert trial['recommendation']['decision'] == 'hold'
    rejected(lab, exp)

    # 线上阶段即便达标，旧报告中一个未标注的离线样本也会拦截扩量。
    for rid in runs:
        replace_field(lab, 'requests', rid, 'trafficPurpose', 'business')
    replace_field(lab, 'requests', gate['runId'], 'trafficPurpose', None)
    assert '未标注' in rejected(lab, exp)
    # 补齐测试库中三条历史样本的业务来源，验证有依据的旧报告仍可提审。
    replace_field(lab, 'requests', gate['runId'], 'trafficPurpose', 'business')
    policy(lab, riskRules=[dict(itemId='refund', evidenceType='rule', action='rollback',
                                condition=dict(keyword='隔离风险'))])
    ops, overview, before = summary()
    assert ops['business'] == overview['requests']['total'] == 3 and before['exposureTotal'] == 2
    assert not before['gate']['stale'] and before['gate']['sourceNotice']
    assert before['recommendation']['decision'] == 'recommend'
    assert before['assignmentStats'] == dict(A=1, B=1, excluded=0)
    non_business = []
    for origin in ['fixture', 'shadow', 'unspecified']:
        body = dict(message='隔离风险', channel='support', occurredAt=stamp(), turnId=uid(),
                    trafficPurpose='business', **upstream(exp, 'B'))
        t = lab.call('POST', f'/agents/{lab.agent}/sessions/{uid()}/turns', body, source=origin)
        assert not t['assignment'] and t['releaseId'] == lab.release
        data = lab.wait(t['runId'])
        non_business.append(t['runId'])
        assert data['request']['trafficPurpose'] == ('acceptance' if origin == 'fixture' else origin)
        result = lab.call('POST', end(lab, t), dict(eventId=uid(), lastTurnId=t['turnId']), source=origin)
        inspection = until(lab, '/inspections/' + result['inspectionId'], {'skipped'})
        assert not inspection['findings'] and not inspection['repairIds']
    ops, overview, current = summary()
    inspections = lab.call('GET', f'/inspections?agentId={lab.agent}')
    assert inspections['decisionPurpose'] == 'business' and inspections['excluded'] == 3
    assert inspections['summary']['sessions'] == 3
    assert {rid for row in inspections['items'] if row['excluded'] for rid in row['runIds']} == set(non_business)
    for key, expected in dict(onlineAccepted=6, business=3, acceptance=1, shadow=1, unspecified=1).items():
        assert ops[key] == overview['traffic'][key] == expected, (key, ops, overview['traffic'])
    assert overview['requests']['total'] == 3 and ops['exposures'] == overview['experiments']['items'][0]['exposures'] == 2
    assert current['recommendation']['reportDigest'] == before['recommendation']['reportDigest']
    assert current['assignmentStats'] == before['assignmentStats'] and current['activeBps'] == 100
    # 同一候选复测非业务请求只能用于排查，不能成为发布依据。新报告不影响原有活动实验的审批与停流。
    for group, expected in ((runs, 'pass'), (runs + non_business, 'blocked')):
        batch = lab.call('POST', f'/agents/{lab.agent}/replays', dict(candidateId=gate['candidateId'],
                         baselineReleaseId=lab.release, cases=[dict(runId=r) for r in group],
                         selectedNodes=[dict(nodePath=['answer'])]))
        done = until(lab, '/replays/' + batch['batchId'], {'completed'})
        report = lab.call('GET', '/gates/' + done['gateId'])
        assert report['decisionPurpose'] == 'business' and report['decision'] == expected, report['checks']
        assert report['sourceCounts']['business'] == 2
    assert all(report['sourceCounts'][k] == 1 for k in ['shadow', 'acceptance', 'unspecified'])
    assert '仅供复核' in report['reason']
    pending = submit(lab, exp)
    assert pending['status'] == 'pending'
    replace_field(lab, 'requests', gate['runId'], 'trafficPurpose', None)
    latest = lab.call('GET', path)
    error = lab.call('POST', '/approvals/' + pending['approvalId'] + '/decisions',
                     dict(expectedRevision=pending['revision'], experimentRevision=latest['revision'],
                          decision='approve', reason='旧版报告必须重新核对来源'), code=409)
    assert error['error']['code'] == 'GATE_BLOCKED' and lab.call('GET', path)['activeBps'] == 100
    stop(lab, exp)
    for bad in [gate, report]:
        error = lab.call('POST', f'/agents/{lab.agent}/experiments',
                         plan(lab, bad, [dict(metricId='successRate')]), code=409)
        assert error['error']['code'] == 'GATE_BLOCKED'
    replace_field(lab, 'requests', gate['runId'], 'trafficPurpose', 'business')
    trial = lab.call('POST', f'/agents/{lab.agent}/experiments', plan(lab, gate, [dict(metricId='successRate')]))
    assert trial['activeBps'] == 0


def knowledge(lab):
    """共享知识的历史对照允许明确补充题，不接受来源不明的历史请求。"""
    from quality_review_knowledge import asset, edit, impact, library, prepare, published
    lib, route, chunk = library(lab, '售后历史来源验收', '退款到账约七天')
    prepare(lab, dict(libraries=[lib]))
    rid = lab.turn('退款', session=uid())['runId']
    lab.wait(rid)
    _, path, check = impact(lab, repair(lab, edit(lib, chunk, '退款到账约五天')))
    assert check['canPublish'] and {c.get('runId') for c in check['affectedCases']} == {None, rid}
    gate_id = check['results'][0]['gateId']
    replace_field(lab, 'gates', gate_id, 'decisionPurpose', None)
    assert lab.call('GET', path + '/impact')['canPublish']
    replace_field(lab, 'requests', rid, 'trafficPurpose', None)
    blocked = lab.call('GET', path + '/impact')
    assert not blocked['canPublish'] and blocked['results'][0]['stale']
    published(lab, path, check, 409)
    assert asset(lab, 'GET', route)['chunks'][0]['answer'] == '退款到账约七天'
    replace_field(lab, 'requests', rid, 'trafficPurpose', 'acceptance')
    published(lab, path, check)
    assert asset(lab, 'GET', route)['chunks'][0]['answer'] == '退款到账约五天'


def browser(lab):
    from quality_browser_fixture import Hub
    publish(lab)
    policy(lab, stageDefaults=[dict(metricId='successRate', absoluteLimit=95, sampleUnit='session')])
    lab.model.answers['会话深检'] = dict(findings=[])
    probe = lab.turn('来源展示', session='desktop-acceptance')
    lab.wait(probe['runId'])
    lab.call('POST', end(lab, probe), dict(eventId=uid(), lastTurnId=probe['turnId']), source=True)
    with ThreadingHTTPServer(('127.0.0.1', 0), Hub) as server:
        server.rt = lab.rt
        server.meta = dict(origin='http://127.0.0.1:' + str(server.server_port),
                           fixture='phase1-quality', agentId=lab.agent)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            subprocess.run(['node', 'browser_phase1_quality.cjs', str(server.server_port), lab.agent],
                           cwd=Path(__file__).parent, timeout=120, check=True)
        finally:
            server.shutdown()
            worker.join(5)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mysql', action='store_true')
    parser.add_argument('--browser', action='store_true')
    parser.add_argument('cases', nargs='*')
    options = parser.parse_args()
    checks = {case.__name__: case for case in [metrics, scores, proof, scope, knowledge]}
    if options.browser:
        checks['browser'] = browser
    with temporary_mysql() if options.mysql else nullcontext():
        for name in options.cases or checks:
            if name not in checks:
                parser.error('未知测试项 ' + name)
            with Lab() as fixture:
                assert fixture.rt.port not in (8080, 18080)
                checks[name](fixture)
            print('通过', name, 'MySQL' if options.mysql else 'SQLite', flush=True)

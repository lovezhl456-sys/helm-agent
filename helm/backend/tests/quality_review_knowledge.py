"""R03/R04/R10/R12。通过临时 Java、模型替身与独立数据库验证共享知识的实际发布组合。"""
import base64
import json
import re
import sqlite3
import threading
import time
from contextlib import closing

from agent_workspace import graph
from quality_support import Lab, uid
from quality_us2 import policy, publish
from quality_us4 import create, until
from quality_us7 import approve, effect, upstream
from runtime_support import await_value


def asset(lab, method, route, body=None, expected=(200, 201)):
    status, value = lab.rt.api(method, route, body, uid())
    assert status in expected, (route, status, str(value)[:280])
    return value


def library(lab, name, answer):
    head = asset(lab, 'POST', '/knowledge-bases', {'name': name})
    path = '/knowledge-bases/' + head['id']
    asset(lab, 'POST', path + '/faqs', dict(question='退款', answer=answer, revision=head['revision']))
    return head['id'], path, asset(lab, 'GET', path)['chunks'][0]


def prepare(lab, config):
    lab.agent = lab.new_agent(config)
    lab.release = lab.register(lab.agent)
    publish(lab)
    policy(lab, repairMode='auto', gates=[dict(itemId='refund', mode='must')])
    lab.model.answers.clear()
    lab.model.answers['回归评测'] = {'scores': [dict(itemId='refund', status='pass', reason='版本流转测试')]}


def edit(lib, chunk, answer):
    return dict(objectKind='knowledge', resourceId=lib, chunkId=chunk['id'],
                sourceRevision=chunk['revision'], fieldPath='content', after={'answer': answer})


def impact(lab, job):
    task = until(lab, '/repairs/' + job['repairId'], {'completed'})
    path = '/knowledge-changes/' + task['knowledgeChangeId']
    check = await_value(lambda: lab.call('GET', path + '/impact'),
                        lambda d: len(d['batchIds']) == len(d['references']), timeout=30)
    return task, path, check


def published(lab, path, check, expected=200):
    body = {k: check[k] for k in ('batchIds', 'impactId', 'impactDigest')}
    return lab.call('POST', path + '/publish', dict(body, expectedRevision=check['revision'],
                                                   reason='隔离验收核对全部发布版本'), expected)


def mixed(lab):
    events = []
    lib, kb, chunk = library(lab, '混合修复', '政策时限：72小时')
    prepare(lab, dict(persona='时限助手。提取政策时限中的数字并直接拼接小时。', libraries=[lib]))

    def reply(req):
        fixed = '按单位换算' in req['messages'][0]['content']
        hit = re.search(r'政策时限：(\d+)(小时|天)', req['messages'][-1]['content'])
        if not hit:
            return '未召回'
        hours = int(hit[1]) * (24 if fixed and hit[2] == '天' else 1)
        events.append((fixed, hit[0], hours))
        return f'{hours}小时'

    def score(req):
        output = json.loads(req['messages'][-1]['content'])['outputs'][0]['text']
        return {'scores': [dict(itemId='refund', status='pass' if output == '72小时' else 'fail', reason=output)]}

    lab.model.answers.update({'时限助手': reply, '回归评测': score})
    original = lab.wait(lab.turn('退款')['runId'])['request']
    assert original['outputs'][0]['text'] == '72小时'
    prompt = dict(objectKind='prompt', nodeId='answer', fieldPath='instruction', after='时限助手。按单位换算。')
    job = create(lab, [edit(lib, chunk, '政策时限：3天'), prompt])
    task, path, report = impact(lab, job)
    gate = lab.call('GET', '/gates/' + task['gateId'])
    assert gate['decision'] == 'blocked' and not report['canPublish']
    assert gate['baselineReleaseId'] == gate['releaseId'] == lab.release
    assert (False, '政策时限：3天', 3) in events and all(not e[0] for e in events)
    published(lab, path, report, 409)
    assert asset(lab, 'GET', kb)['chunks'][0]['answer'] == chunk['answer']

    # 同一提示词配可兼容的新表述时，先发布共享内容，再单独执行私有补丁。
    compatible = '政策时限：72小时（即3天）'
    task, path, report = impact(lab, create(lab, [edit(lib, chunk, compatible), prompt]))
    assert report['canPublish'] and all(not e[0] for e in events)
    assert published(lab, path, report)['status'] == 'published'
    private = lab.call('POST', f'/agents/{lab.agent}/replays',
                       dict(candidateId=task['candidateId'], baselineReleaseId=lab.release,
                            cases=[dict(runId=original['runId'])], selectedNodes=['answer']))
    replay = '/replays/' + private['batchId']
    result = until(lab, replay, {'completed'})
    assert result['gateDecision'] == 'pass' and 'impactId' not in result
    case = lab.call('GET', replay + '/cases/' + result['cases'][0]['caseId'])
    assert any(e[0] for e in events)
    for side in ('baseline', 'candidate'):
        recall = next(d for d in case[side]['decisions'] if d['type'] == 'knowledge')
        assert recall['resultSource'] == 'executed' and recall['result']['hits'][0]['text'] == compatible


def serving_versions(lab):
    only_b, kb, old = library(lab, '仅候选引用', '初始内容')
    both, shared, shared_old = library(lab, 'A、B 共用', '共同政策')
    child = graph('查单', '{{text}}')
    saved = asset(lab, 'POST', '/workflows', {'graph': child})
    prepare(lab, dict(libraries=[both], flows=[dict(workflowId=saved['id'], intent='refund',
                                                    priority=1, description='退款')]))
    lab.model.intent = 'refund'
    t = lab.turn('退款')
    assert lab.wait(t['runId'])['request']['status'] == 'succeeded'
    previous = impact(lab, create(lab, edit(both, shared_old, '共同政策第二版')))
    assert previous[2]['canPublish'] and len(previous[2]['references']) == 1
    child['nodes'].append(dict(id='kb', name='检索', type='knowledge', x=100, y=120,
                               config=dict(libraryId=only_b, query='{{question}}', topK='3')))
    child['edges'] = [{'id': a+'_'+b, 'port': 'next', 'from': a, 'to': b}
                      for a, b in [('in', 'kb'), ('kb', 'out')]]
    updated = asset(lab, 'PUT', '/workflows/' + saved['id'], dict(graph=child, revision=saved['revision']))
    req = create(lab, dict(objectKind='workflow', resourceId=saved['id'], fieldPath='workflowRevision',
                           after=updated['revision']), cases=[dict(runId=t['runId'])])
    job = until(lab, '/repairs/' + req['repairId'], {'completed'})
    cfg = dict(routingMode='upstream', groupMapping={'control': 'A', 'trial': 'B'},
               stages=[dict(targetBps=500), dict(targetBps=10000)], gateId=job['gateId'],
               candidateId=job['candidateId'], baselineReleaseId=lab.release)
    exp = lab.call('POST', '/agents/' + lab.agent + '/experiments', cfg)['experimentId']
    effect(lab, exp, approve(lab, exp), 1)
    assert lab.call('GET', previous[1] + '/impact')['stale']
    published(lab, previous[1], previous[2], 409)

    def live_b():
        trace = lab.wait(lab.turn('退款', **upstream(exp, 'trial'))['runId'])
        assert trace['exposure']['arm'] == 'B'
        return [h['text'] for c in trace['calls'] if c['targetId'] == only_b for h in c['result']['hits']]

    assert live_b() == ['初始内容']
    error = asset(lab, 'PUT', kb + '/chunks/' + old['id'], dict(revision=old['revision'], question='退款',
                  answer='跳过了审核', active=True), (409,))['error']
    assert error['code'] == 'KNOWLEDGE_REVIEW_REQUIRED'
    version_b = error['references'][0]['releaseId']
    assert version_b != lab.release
    head = asset(lab, 'GET', kb)
    asset(lab, 'DELETE', kb, {'revision': head['revision']}, (409,))
    assert live_b() == ['初始内容']
    _, path, report = impact(lab, create(lab, edit(both, shared_old, '共享新政策')))
    assert report['canPublish'] and len(set(report['batchIds'])) == 2
    assert report['affectedExperimentIds'] == [exp]
    assert all(ref['experimentId'] == exp for ref in report['references'])
    assert {r['releaseId'] for r in report['results']} == {version_b, lab.release}
    for result in report['results']:
        batch = lab.call('GET', '/replays/' + result['batchId'])
        assert batch['releaseId'] == batch['baselineReleaseId'] == result['releaseId']
    published(lab, path, dict(report, batchIds=report['batchIds'][:1]), 409)
    first_switch = published(lab, path, report)
    assert first_switch['toRevision'] == first_switch['fromRevision'] + 1
    assert asset(lab, 'GET', shared)['chunks'][0]['answer'] == '共享新政策'
    assert live_b() == ['初始内容']
    _, path, report = impact(lab, create(lab, edit(only_b, old, '完成审核'), baseReleaseId=version_b))
    assert report['canPublish'] and len(report['references']) == 1
    second_switch = published(lab, path, report)
    assert live_b() == ['完成审核']
    detail = lab.call('GET', '/experiments/' + exp)
    rec = detail['recommendation']
    assert rec['gateStale'] and rec['decision'] == 'hold' and not detail['canAppendStages']
    segments = rec['knowledgeSegments']
    assert len(segments) == 3 and all(x['actualGroups']['B'] >= 1 for x in segments)
    assert all(set(x['actualGroups']) == {'A', 'B'} and 'metrics' in x for x in segments)
    assert [x['fromMs'] for x in segments[1:]] == [first_switch['publishedMs'], second_switch['publishedMs']]
    assert all(not {'libraryId', 'knowledgeChangeId'} & set(change) for part in segments for change in part['switches'])


def tags(lab):
    doc = '/knowledge-bases/' + asset(lab, 'POST', '/knowledge-bases', {'name': '覆盖重排'})['id']

    def rows():
        return asset(lab, 'GET', doc)['chunks']

    def upload(raw, key=None, expected=200):
        data = base64.b64encode(('场景,内容\n' + raw).encode()).decode()
        mapping = dict(search=['场景'], display=['内容'], metadata=[])
        if key:
            mapping['identityColumn'] = key
        return asset(lab, 'POST', doc+'/import', dict(filename='条款.csv', data=data, mapping=mapping,
                     revision=asset(lab, 'GET', doc)['revision'], replace=True), (expected,))

    upload('退款,原渠道\n发货,物流跟踪\n')
    for row in rows():
        asset(lab, 'PUT', doc+'/chunks/'+row['id'], dict(row, tags=[row['original']['场景']]))
    initial = {r['original']['场景']: r['id'] for r in rows()}
    upload('新增,第一行\n发货,物流跟踪\n退款,原渠道\n')
    for row in rows():
        name = row['original']['场景']
        if name in initial:
            assert row['id'] == initial[name] and row['tags'] == [name]
        else:
            assert not row['tags']
    hit = asset(lab, 'POST', doc+'/search', dict(query='发货', contentTags=['退款']))['hits']
    assert all('物流' not in r['text'] for r in hit)
    upload('退款,已变更\n发货,物流跟踪\n', key='场景')
    assert rows()[0]['id'] == initial['退款'] and rows()[0]['tags'] == ['退款']
    prior = rows()
    upload('退款,已变更\n退款,第二条\n', key='场景', expected=400)
    upload('退款,已变更\n退款,已变更\n', expected=409)
    assert rows() == prior
    upload('新场景,已变更\n')
    assert not rows()[0]['tags'] and rows()[0]['id'] not in initial.values()


def large_history(lab, full=False):
    """R12 按首次实测记录扩充不同的历史请求，核实分段、断点恢复和完整分母。"""
    lib, _, chunk = library(lab, '高频问题', '原答案')
    prepare(lab, {'libraries': [lib]})
    turn = lab.turn('退款')
    trace = lab.wait(turn['runId'])
    call = next(c for c in trace['calls'] if c['type'] == 'knowledge')
    assert call['result']['hits'][0]['id'] == chunk['id']
    database = lab.rt.dir / 'workflows.sqlite3'
    now = int(time.time() * 1000)

    def seed(count):
        with closing(sqlite3.connect(database)) as db, db:
            def insert(table, key, parent, state, value):
                record = dict(value, id=key, agentId=lab.agent, parentId=parent, status=state)
                db.execute('INSERT INTO quality_' + table + ' VALUES(?,?,?,?,?,?,?,?)',
                           (key, lab.agent, parent, state, 1, now, now, json.dumps(record)))

            for _ in range(count):
                run, session = uid(), uid()
                insert('requests', run, session, 'succeeded', dict(trace['request'], runId=run,
                       sessionKey=session, turnId=uid(), terminalMs=now, releaseId=lab.release))
                insert('inspection_turns', run, None, 'checked', dict(runId=run))
                insert('calls', uid(), run, 'succeeded', dict(call, runId=run, callId=uid(), attemptId=uid()))

    for count in (999, 1000, 1001):
        seed(count - 1 if count == 999 else 1)
        reached, resume = threading.Event(), threading.Event()
        approved = {'scores': [dict(itemId='refund', status='pass', reason='已核验')]}

        def pause(_):
            reached.set()
            resume.wait(timeout=25)
            return approved

        lab.model.answers['回归评测'] = pause
        try:
            job = create(lab, edit(lib, chunk, '新答案'), cases=[dict(runId=turn['runId'])])
            task = until(lab, '/repairs/' + job['repairId'], {'testing'}, timeout=20)
            batch_id = task['lastBatchId']
            url = '/replays/' + batch_id
            assert reached.wait(20), '等待首批评分超时'
            current = lab.call('GET', url)
            assert current['acceptedCount'] == count + 1
            assert current['segmentCount'] == (count + 100) // 100
            path = '/knowledge-changes/' + task['knowledgeChangeId']
            report = lab.call('GET', path + '/impact')
            assert not report['canPublish'] and len(report['affectedCases']) == count + 1
            if count != 1000:
                cancelled = lab.call('POST', url + '/cancel', dict(expectedRevision=current['revision'],
                                                                    reason='核验边界值后取消'))
                assert cancelled['status'] == 'cancelled' and not cancelled.get('gateId')
                continue
            # 默认在断点补入已评测的归档，首尾样本再走真实执行器。完整模式逐条跑完 1001 条。
            if not full:
                lab.rt.end(crash=True)
                with closing(sqlite3.connect(database)) as db, db:
                    db.execute("""UPDATE quality_cases SET state='completed',
                        doc=json_set(doc,'$.status','completed','$.scores',json(?))
                        WHERE parent_id=? AND json_extract(doc,'$.originalRunId')!=?
                        AND json_extract(doc,'$.originalRunId')!=''""",
                               (json.dumps(approved['scores']), batch_id, turn['runId']))
                    assert db.execute('SELECT changes()').fetchone()[0] == 1998
        finally:
            lab.model.answers['回归评测'] = approved
            resume.set()
        if not full:
            lab.rt.start()
        final = until(lab, url, {'completed'}, timeout=600 if full else 40)
        assert final['completedSegments'] == final['segmentCount'] == 11
        assert final['completedCount'] == final['acceptedCount'] == 1001
        gate = lab.call('GET', '/gates/' + final['gateId'])
        assert gate['decision'] == 'pass' and gate['checks'][0]['passed'] == 1001
        report = lab.call('GET', path + '/impact')
        assert report['canPublish'] and report['results'][0]['missingCases'] == []
        if full:
            assert len(report['results'][0]['previews']) == 2002


def run():
    with Lab(seed=False) as lab:
        assert lab.rt.port not in (8080, 8794)
        tags(lab)
        mixed(lab)
        serving_versions(lab)
        large_history(lab)
    return dict(table=True, mixed=True, activeRelease=True, history=1000, checked=1001)


if __name__ == '__main__':
    print(run())

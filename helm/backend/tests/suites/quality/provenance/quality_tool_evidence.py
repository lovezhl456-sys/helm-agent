"""模型、MCP、独立模板分别验收，故意让评分替身始终通过，暴露错误的执行证据。"""
import json

from tests.support.agent_workspace import graph
from tests.support.authoring_fixture import AuthoringFixture
from tests.support.quality.knowledge import asset
from tests.support.quality.quality_support import Lab
from tests.support.quality.standards import policy
from tests.support.quality.repairs import create, until


def configure(lab, targets):
    path = '/agents/' + lab.agent + '/standards/drafts'
    items = [dict(itemId=key, title=title, judge='逐项检查证据', condition='退款', evidence=['回放记录'])
             for key, title in [('args', '参数有效'), ('reply', '回复有效'), ('booked', '实际到账')]]
    items[-1]['outcomeAction'] = 'refund'
    draft = lab.call('POST', path, dict(generationMode='manual', items=items))
    lab.call('POST', path + '/' + draft['draftId'] + '/decisions',
             dict(decision='approve', expectedRevision=draft['revision']))
    policy(lab, repairMode='auto', replayTargets=targets, gates=[dict(itemId='args', mode='must')])

    def score(req):
        calls = json.loads(req['messages'][-1]['content'])['calls']
        refs = [c['callId'] for c in calls if c['type'] == 'mcp']
        return {'scores': [dict(itemId=i['itemId'], status='pass', reason='固定控制变量',
                                callIds=refs if i['itemId'] != 'reply' else []) for i in items]}

    lab.model.answers['回归评测'] = score
    lab.model.answers['模拟工具'] = {'content': [{'type': 'text', 'text': '模拟成功'}], 'isError': False}


def result(lab, batch):
    url = '/replays/' + batch
    done = until(lab, url, {'completed'})
    gate = lab.call('GET', '/gates/' + done['gateId'])
    sample = lab.call('GET', url + '/cases/' + done['cases'][0]['caseId'])
    assert gate['decision'] == done['gateDecision']
    assert 'test-mcp-credential' not in json.dumps([gate, sample])
    return gate, gate['changeCoverage'][0], sample['candidate']


def auto(lab, run, patch):
    task = create(lab, patch, cases=[dict(runId=run)])
    built = until(lab, '/repairs/' + task['repairId'], {'completed'})
    return result(lab, built['lastBatchId'])


def check(lab, fixture):
    def service(name):
        return asset(lab, 'POST', '/mcp/servers', dict(name=name, endpoint=fixture.url + '/mcp',
                     token='test-mcp-credential', tools=[fixture.echo, dict(fixture.echo, name='other')]))

    primary, secondary = service('主登记'), service('同名工具的另一个服务')
    echo, other, wrong = primary['id'] + '/echo', primary['id'] + '/other', secondary['id'] + '/echo'
    lab.agent = lab.new_agent(dict(tools=[echo, other, wrong]))
    lab.release = lab.register(lab.agent)
    targets = [dict(resourceId=x, revision=1, access='read') for x in (echo, other, wrong)]
    configure(lab, targets)
    lab.model.tool = True
    run = lab.turn('退款')['runId']
    trace = lab.wait(run)
    assert trace['request']['status'] == 'succeeded'
    assert [c['targetId'] for c in trace['calls'] if c['type'] == 'mcp'] == [echo]
    schema = dict(fixture.echo['inputSchema'], additionalProperties=False)

    def patch(target=echo, field='inputSchema', after=schema, **extra):
        service_id, name = target.split('/')
        return dict(objectKind='mcp', nodeId='answer', toolName=name, resourceId=service_id,
                    fieldPath=field, after=after, **extra)

    lab.model.tool = False
    gate, proof, side = auto(lab, run, patch())
    assert gate['decision'] == 'blocked' and proof['definitionOffered'] and not proof['toolRequested']
    assert not proof['covered'] and not proof['callIds'] and side['scores'][0]['status'] == 'pass'
    for expected, decision in [('call', 'blocked'), ('skip', 'pass')]:
        gate, proof, _ = auto(lab, run, patch(field='description', after='避免发起不必要的操作', expectedToolUse=expected))
        assert gate['decision'] == decision and proof['expectedToolUse'] == expected, proof

    lab.model.tool = True
    for target in (other, wrong):
        gate, proof, side = auto(lab, run, patch(target))
        assert gate['decision'] == 'blocked' and proof['definitionOffered'] and not proof['covered'], proof
        assert not proof['toolRequested'] and not proof['callIds']
        assert [d['targetId'] for d in side['decisions'] if d['type'] == 'mcp'] == [echo]

    gate, proof, side = auto(lab, run, patch())
    assert gate['decision'] == 'pass' and proof['covered'], proof
    assert all(proof[k] for k in ['definitionOffered', 'toolRequested', 'argumentsMatched', 'toolInvoked', 'toolSucceeded'])
    tool = next(d for d in side['decisions'] if d['type'] == 'mcp')
    evidence = tool['toolEvidence']
    assert proof['callIds'] == [tool['callId']] and evidence['modelCallId'] in proof['modelCallIds']
    assert evidence['actualRevision'] == evidence['revision'] == proof['targetRevision'] == 1
    assert evidence['actualServerId'] == primary['id'] and tool['input'] == fixture.calls[-1]['arguments']

    # 仅复用历史工具结果的手动回放，仍使用原值，但不能作为候选的执行证据。
    saved_calls = len(fixture.calls)
    manual = lab.call('POST', '/agents/' + lab.agent + '/replays',
                      dict(candidateId=gate['candidateId'], baselineReleaseId=lab.release,
                           cases=[dict(runId=run)], selectedNodes=[]))
    archived, proof, side = result(lab, manual['batchId'])
    assert archived['decision'] == 'blocked' and not proof['toolInvoked'] and not proof['covered']
    assert len(fixture.calls) == saved_calls
    assert all(d['resultSource'] == 'history' for d in side['decisions'] if d['type'] == 'mcp')

    # 旧报告没有此版本证据，不能继续用来审批。
    lab.edit("UPDATE quality_gates SET doc=json_remove(doc, '$.changeCoverage[0].evidenceVersion') WHERE id=?",
             (gate['gateId'],))
    assert lab.call('GET', '/gates/' + gate['gateId'])['stale']

    for schema_error in (dict(schema, properties={'text': {'type': 'integer'}}),
                         dict(schema, properties={'id': {'type': 'string'}}, required=['id'])):
        before = len(fixture.calls)
        gate, proof, side = auto(lab, run, patch(after=schema_error))
        assert len(fixture.calls) == before + 1, '仅基线允许派发'
        assert gate['decision'] == 'blocked' and proof['toolRequested'] and not proof['argumentsMatched']
        failed = next(d for d in side['decisions'] if d['type'] == 'mcp')
        assert not proof['toolInvoked'] and failed['status'] == 'failed' and failed['error']['code'] == 'FIELD_VALUE_INVALID'

    fixture.behavior = 'tool-error'
    gate, proof, side = auto(lab, run, patch())
    assert gate['decision'] == 'blocked' and proof['toolInvoked'] and not proof['toolSucceeded']
    assert next(d for d in side['decisions'] if d['type'] == 'mcp')['status'] == 'failed'
    fixture.behavior = 'normal'

    policy(lab, replayTargets=[])
    saved_calls = len(fixture.calls)
    gate, proof, side = auto(lab, run, patch())
    assert gate['decision'] == 'blocked' and proof['simulated'] and proof['argumentsMatched'] and not proof['toolInvoked']
    assert len(fixture.calls) == saved_calls
    scores = side['scores']
    assert [s['status'] for s in scores] == ['pass', 'pass', 'unknown'], scores
    assert [s['simulated'] for s in scores] == [True, False, True], scores
    assert not scores[2]['evidenceRefs'] and scores[2]['requiresOutcome']

    # 升级修订后，旧修订的回放许可不能挪给新修订。
    changed = asset(lab, 'PUT', '/mcp/servers/' + primary['id'], dict(name=primary['name'],
                    endpoint=fixture.url + '/mcp', revision=1, tools=[fixture.echo, dict(fixture.echo, name='other')]))
    assert changed['revision'] == 2
    gate, proof, _ = auto(lab, run, patch(field='revision', after=2))
    assert proof['targetRevision'] == 2 and gate['decision'] == 'blocked'
    policy(lab, replayTargets=[dict(resourceId=echo, revision=2, access='read')])
    gate, proof, side = auto(lab, run, patch(field='revision', after=2))
    assert gate['decision'] == 'pass' and proof['targetRevision'] == 2, proof
    assert next(d for d in side['decisions'] if d['type'] == 'mcp')['toolEvidence']['actualRevision'] == 2


def template(lab):
    flow = graph('独立模板测试', '{{text}}')
    flow['nodes'].append(dict(id='render', name='模板', type='prompt', x=100, y=0, config=dict(template='原内容 {{question}}')))
    flow['edges'] = [{'id': a + b, 'port': 'next', 'from': a, 'to': b} for a, b in [('in', 'render'), ('render', 'out')]]
    saved = asset(lab, 'POST', '/workflows', dict(graph=flow))
    lab.agent = lab.new_agent(dict(flows=[dict(workflowId=saved['id'], intent='refund', description='退款', priority=1)]))
    lab.release = lab.register(lab.agent)
    configure(lab, [])
    lab.model.intent = 'refund'
    run = lab.turn('退款')['runId']
    trace = lab.wait(run)
    node = next(s['nodeId'] for s in trace['steps'] if s['type'] == 'prompt' and s['output']['text'] == '原内容 退款')
    gate, proof, side = auto(lab, run, dict(objectKind='prompt', nodeId=node, fieldPath='template', after='新内容 {{question}}'))
    assert gate['decision'] == 'pass' and proof['covered'] and proof['stepEvidence'], proof
    assert not proof['callIds'] and not any(d['nodeId'] == node for d in side['decisions'])
    assert next(s['output']['text'] for s in side['steps'] if s['nodeId'] == node) == '新内容 退款'


def mixed_action(lab, fixture):
    """同一侧另有一笔真实退款，也不能拿来证明模型引用的模拟操作已经到账。"""
    from tests.support.quality.repairs import CHANGES
    from tests.support.quality.business import boot_business
    from tests.support.runtime_support import await_value
    _, read, *_ = boot_business(lab, fixture)
    configure(lab, [])
    policy(lab, outcomeMappings=[dict(actionType='refund', targetId=read, operationIdPath='response.operationId',
                    statusPath='response.status', allowedSources=['node'], statusMap={'credited': 'succeeded'})])
    lab.model.state = 'credited'
    run = lab.turn('退款')['runId']
    lab.wait(run)
    original = await_value(lambda: lab.call('GET', '/outcomes?agentId=' + lab.agent)['items'],
                           lambda rows: rows and rows[0]['status'] == 'succeeded')[0]
    _, _, side = auto(lab, run, CHANGES[1])
    assert any(c['resultSource'] == 'history' and c['historicalCallId'] == original['callId'] for c in side['decisions'])
    assert side['scores'][2]['simulated']
    assert side['scores'][2]['status'] == 'unknown' and not side['scores'][2]['evidenceRefs']

    def score(req):
        calls = json.loads(req['messages'][-1]['content'])['calls']
        real = next(d for d in calls if d['targetId'] == read)
        return {'scores': [dict(itemId=i, status='pass', reason='仅引用真实回执', callIds=[real['callId']])
                           for i in ('args', 'reply', 'booked')]}

    lab.model.answers['回归评测'] = score
    _, _, side = auto(lab, run, CHANGES[1])
    assert side['scores'][2]['status'] == 'pass' and not side['scores'][2]['simulated']
    assert side['scores'][2]['evidenceRefs'][0]['outcomeId'] == original['outcomeId']


def run():
    fixture = AuthoringFixture()
    try:
        with Lab(seed=False) as lab:
            assert lab.rt.port not in (8080, 18080)
            check(lab, fixture)
            template(lab)
            mixed_action(lab, fixture)
            print('仅模型、其他工具、同名异服务、正确调用、历史复用、独立模板均通过。已核对版本、参数类型、工具报错、预期拒调和模拟分项。')
    finally:
        fixture.close()
    from tests.suites.quality.provenance.quality_tool_policy import run as policy_versions
    from tests.suites.quality.provenance.quality_guard_replay import run as guarded_replay
    policy_versions()
    guarded_replay()


if __name__ == '__main__':
    run()

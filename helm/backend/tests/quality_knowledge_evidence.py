"""共享知识按实际引用路径、指定问题和最终交付切片验收，评分替身全部判 pass。"""
import json
from agent_workspace import graph
from quality_review_knowledge import asset, edit, impact, library, prepare, published
from quality_support import Lab, uid
from quality_us4 import create


def faq(library_id, question='换货窗口', answer='签收起三天内可换货', **extra):
    return dict(objectKind='knowledge', resourceId=library_id, fieldPath='content',
                after=dict(question=question, answer=answer, active=True, **extra))


def validate_gate(lab, check):
    for report in check['results']:
        gate = lab.call('GET', '/gates/' + report['gateId'])
        assert gate['decision'] == report['status']
        assert gate['knowledgeChangeId'] == check['knowledgeChangeId']
        assert gate['changeCoverage'][0]['covered'] == report['previewCovered']
        assert gate['knowledgeEvidenceDigest'] == report['evidenceDigest']
        assert report['checks'][0]['passed'] > 0, '固定评分为通过，单独检验切片证据'


def missing_new(lab):
    # 一个引用方正常命中新条目，另一个引用方只查固定问题，不能借用首个版本的结论。
    lib, route, existing = library(lab, '各自的命中证据', '原退款答复')
    prepare(lab, dict(libraries=[lib]))
    first = lab.agent
    flow = graph('固定问题', '{{text}}')
    flow['nodes'].append(dict(id='fixed', type='knowledge', x=100, y=50,
                              config=dict(libraryId=lib, query='退款', topK='1')))
    flow['edges'] = [{'id': a + b, 'port': 'next', 'from': a, 'to': b} for a, b in [('in', 'fixed'), ('fixed', 'out')]]
    child = asset(lab, 'POST', '/workflows', dict(graph=flow))
    prepare(lab, dict(flows=[dict(workflowId=child['id'], intent='refund', description='退款', priority=1)]))
    lab.model.intent = 'refund'
    _, path, check = impact(lab, create(lab, faq(lib)))
    validate_gate(lab, check)
    assert not check['canPublish'] and len(check['results']) == 2
    reports = {r['agentId']: r for r in check['results']}
    assert reports[first]['status'] == 'pass'
    blocked = reports[lab.agent]
    assert blocked['status'] == 'blocked' and '未命中候选切片' in blocked['missingPaths'][0]['reason']
    assert len(blocked['previews']) == 2
    assert all(x['hits'][0]['id'] == existing['id'] for x in blocked['previews'])
    published(lab, path, check, 409)
    assert asset(lab, 'GET', route)['chunkCount'] == 1


def merged_top_k(lab):
    # 目标库单独返回了新增 FAQ，但全局前三条全部来自另一库，实际答复没有用到该条记录。
    distractor = asset(lab, 'POST', '/knowledge-bases', {'name': '同问题的其他来源'})
    for n in range(3):
        asset(lab, 'POST', '/knowledge-bases/' + distractor['id'] + '/faqs',
              dict(question='换货窗口', answer='其他来源 ' + str(n), revision=n + 1))
    lib = asset(lab, 'POST', '/knowledge-bases', {'name': '合并时被排除的库'})['id']
    prepare(lab, dict(libraries=[distractor['id'], lib]))
    # 本用例固定同分时目标切片的排序，不依赖随机 UUID。
    patch = dict(faq(lib), newFaq=True, chunkId='ffffffff-ffff-4fff-bfff-ffffffffffff')
    _, path, check = impact(lab, create(lab, patch))
    validate_gate(lab, check)
    report = check['results'][0]
    candidate = next(p for p in report['previews'] if p['side'] == 'candidate')
    assert candidate['retrievedCount'] == 1 and candidate['hits'] == []
    assert not check['canPublish'] and not report['previewCovered']
    published(lab, path, check, 409)


def tag_exclusion(lab):
    lib = asset(lab, 'POST', '/knowledge-bases', {'name': '没有适用的路径'})['id']
    prepare(lab, dict(libraries=[lib], contentTags=['退款']))
    _, path, check = impact(lab, create(lab, faq(lib, tags=['换货'])))
    validate_gate(lab, check)
    assert not check['canPublish']
    assert any('所有引用路径' in x['reason'] for x in check['results'][0]['missingCases'])
    published(lab, path, check, 409)


def lifecycle(lab):
    lib = asset(lab, 'POST', '/knowledge-bases', {'name': '新增、修订和停用'})['id']
    route = '/knowledge-bases/' + lib
    prepare(lab, dict(libraries=[lib]))
    _, path, check = impact(lab, create(lab, faq(lib)))
    validate_gate(lab, check)
    assert check['canPublish']
    assert check['fromRevision'] == 1 and check['toRevision'] == 2
    for preview in check['results'][0]['previews']:
        if preview['side'] == 'baseline':
            assert preview['libraryRevision'] == 1 and not preview['hits']
        else:
            assert preview['libraryRevision'] == 2 and preview['hits'][0]['id'] == check['chunkId']
            assert preview['hits'][0]['revision'] == 1 and preview['hits'][0]['source'] == 'FAQ'
    published(lab, path, check)
    original = asset(lab, 'GET', route)['chunks'][0]
    assert original['id'] == check['chunkId'] and original['answer'] == check['after']['answer']
    updated = edit(lib, original, '签收起四天内可换货')
    updated['after']['question'] = '换货时限'

    # 模拟旧调用归档篡入候选修订、答案或来源，分数仍然通过，核对时不得采用。
    for field, wrong in [('revision', 1), ('text', '旧政策'), ('source', '另一个来源')]:
        touched = []

        def score(req):
            calls = json.loads(req['messages'][-1]['content'])['calls']
            for call in calls:
                if call['type'] == 'knowledge' and call['side'] == 'candidate':
                    lab.edit("UPDATE quality_decisions SET doc=json_set(doc, ?, ?) WHERE id=?",
                             ('$.result.hits[0].' + field, wrong, call['id']))
                    touched.append(call['id'])
            return dict(scores=[dict(itemId='refund', status='pass', reason='固定评分')])

        lab.model.answers['回归评测'] = score
        _, path, bad = impact(lab, create(lab, updated))
        assert touched and not bad['canPublish'] and bad['results'][0]['missingPaths']
        validate_gate(lab, bad)
        published(lab, path, bad, 409)
    lab.model.answers['回归评测'] = dict(scores=[dict(itemId='refund', status='pass', reason='逐项核验')])
    _, path, check = impact(lab, create(lab, updated))
    validate_gate(lab, check)
    assert check['canPublish']
    previews = check['results'][0]['previews']
    assert {p['input']['query'] for p in previews} == {'换货窗口', '换货时限'}
    for sample in {p['caseId'] for p in previews}:
        pair = {p['side']: p['hits'][0] for p in previews if p['caseId'] == sample}
        assert pair['baseline']['revision'] == 1 and pair['candidate']['revision'] == 2
        assert pair['candidate']['text'] == updated['after']['answer']
    published(lab, path, check)
    revised = asset(lab, 'GET', route)['chunks'][0]
    assert revised['revision'] == 2 and revised['question'] == '换货时限'
    disable = dict(edit(lib, revised, revised['answer']), after=dict(active=False))
    _, path, check = impact(lab, create(lab, disable))
    validate_gate(lab, check)
    assert check['canPublish']
    report = check['results'][0]
    assert all(not p['hits'] for p in report['previews'] if p['side'] == 'candidate')
    assert any(p['hits'][0]['id'] == original['id'] for p in report['previews'] if p['side'] == 'baseline')
    assert '已排除' in report['pathCoverage'][0]['entries'][0]['reason']
    published(lab, path, check)
    assert not asset(lab, 'GET', route)['chunks'][0]['active']
    assert not asset(lab, 'POST', route + '/search', dict(query='换货时限'))['hits']


def run():
    with Lab(seed=False) as lab:
        assert lab.rt.port not in (8080, 18080)
        for item in (missing_new, merged_top_k, tag_exclusion, lifecycle):
            item(lab)
            print(item.__name__, '通过', flush=True)


if __name__ == '__main__':
    run()

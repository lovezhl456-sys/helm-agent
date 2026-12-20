"""准备共享知识候选，检查引用影响并按修订发布。"""
from tests.support.identity import uid
from tests.support.quality.standards import policy, publish
from tests.support.quality.repairs import until
from tests.support.runtime_support import await_value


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

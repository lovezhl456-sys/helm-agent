"""Q46 版本目录、审批证据、权限与万条游标。只允许本进程创建的隔离 Lab。"""
import argparse
from contextlib import nullcontext, closing
import json
import sqlite3
from time import perf_counter, time
from urllib.parse import urlencode
from uuid import UUID

from tests.support.mysql_support import temporary_mysql, dbsql
from tests.support.release.promotion import prepare, serve, arm_risk, check_risk
from tests.support.release.request import submit
from tests.support.quality.knowledge import asset, edit, impact, library, published
from tests.support.identity import stamp, uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.standards import policy, publish
from tests.support.quality.repairs import create, until
from tests.support.quality.admission import qualified
from tests.support.quality.experiments import effect, upstream
from tests.support.team import Member, enable


def url(lab, **filters):
    return f'/agents/{lab.agent}/versions' + ('?' + urlencode(filters) if filters else '')


def read(lab, **filters):
    value = lab.call('GET', url(lab, **filters))
    raw = json.dumps(value, ensure_ascii=False)
    for key in ['profile', 'graph', 'config', 'salt', 'input', 'outputs', 'cases', 'calls', 'evidenceRefs',
                'userId', 'modelId', 'actor', 'requestedBy', 'decidedBy', 'requestBody', 'steps', 'blockingCases']:
        assert f'"{key}":' not in raw, key
    assert '版本验收私密说明' not in raw and lab.key not in raw
    return value


def mutate(lab, sql):
    assert lab.rt.port not in (8080, 18080)
    if getattr(lab.rt, 'mydb', None):
        assert lab.rt.mydb.startswith('qa_')
        dbsql(sql, lab.rt.mydb)
    else:
        lab.edit(sql)


def timeline(lab):
    """首档准入、第二档报告、最新批次是三份不同的证据。"""
    a, b, c, first, second = prepare(lab)
    page = read(lab)
    assert page['stableReleaseId'] == b and page['previousStableReleaseId'] == a
    assert page['occupying']['experimentId'] == second and page['occupying']['activeBps'] == 100
    candidate, promoted, registered = page['items']
    assert [x['releaseId'] for x in page['items']] == [c, b, a]
    assert registered['sourceKind'] == 'initial' and registered['previousStable'] and not registered['stable']
    assert promoted['stable'] and promoted['latestExperiment']['status'] == 'completed'
    assert promoted['latestExperiment']['activeBps'] == 0
    assert promoted['latestExperiment']['lastAppliedBps'] == 10000
    assert promoted['latestExperiment']['experimentId'] == first
    assert not candidate['stable'] and candidate['sourceKind'] == 'repair'
    assert 'approvals' not in candidate['latestExperiment']
    assert len(read(lab, sourceKind='repair')['items']) == 2
    assert read(lab, sourceKind='initial')['items'] == [registered]
    selected = read(lab, releaseId=c)
    old_gate = selected['batches'][0]['gate']
    assert selected['batchCount'] == selected['experimentCount'] == 1
    assert selected['comparison']['baseReleaseId'] == b and selected['comparison']['releaseId'] == c
    assert not selected['restore']['allowed']
    for side in 'AB':
        turn = serve(lab, **upstream(second, side))
    request = submit(lab, second)
    pending = read(lab, releaseId=c)['occupying']
    assert pending['pendingApproval']['status'] == 'pending' and pending['activeBps'] == 100
    assert pending['pendingApproval']['reportVerified']
    approval = lab.call('POST', '/approvals/' + request['approvalId'] + '/decisions',
                        dict(decision='approve', expectedRevision=request['revision'],
                             experimentRevision=request['experimentRevision'], reason='版本验收私密说明'))
    result = read(lab, releaseId=c)
    assert result['occupying']['activeBps'] == 100 and result['stableReleaseId'] == b
    assert result['occupying']['pendingApproval']['status'] == 'approved'
    stage, gate = result['experiments'][0]['approvals']
    assert gate['reportVerified'] and stage['reportVerified'] and stage['reportId'] != gate['reportId']
    assert gate['reportSummary']['kind'] == 'gate' and stage['reportSummary']['kind'] == 'stage'
    assert stage['reportDigest'] == request['reportDigest'] and stage['targetBps'] == 10000
    assert gate['reportSummary']['gateId'] == old_gate['gateId'] and gate['reportDigest'] == old_gate['reportDigest']
    replay = lab.call('POST', f'/agents/{lab.agent}/replays', dict(candidateId=candidate['candidateId'],
                      baselineReleaseId=b, cases=[dict(runId=turn['runId'])], selectedNodes=[dict(nodePath=['answer'])]))
    new = until(lab, '/replays/' + replay['batchId'], {'completed'})
    latest = read(lab, releaseId=c)
    assert latest['batchCount'] == 2 and latest['version']['latestBatch']['gate']['gateId'] == new['gateId'] != old_gate['gateId']
    assert latest['experiments'][0]['gateId'] == old_gate['gateId']
    assert latest['experiments'][0]['approvals'] == [stage, gate]
    effect(lab, second, approval, 2)
    current = read(lab, releaseId=c)
    assert not current.get('occupying') and current['stableReleaseId'] == c and current['previousStableReleaseId'] == b
    assert current['version']['stable'] and current['version']['latestExperiment']['activeBps'] == 0
    previous = read(lab, releaseId=b, compareTo='stable')
    assert previous['comparison']['baseReleaseId'] == c and previous['restore']['allowed']
    restored = lab.call('POST', url(lab) + '/' + b + '/restore-candidates',
                        dict(baseReleaseId=c, dependencyDigest=previous['restore']['dependencyDigest'], reason='版本验收私密说明'))
    copy = read(lab, sourceKind='restore')['items'][0]
    assert copy['releaseId'] == restored['releaseId'] and copy['restoreFromReleaseId'] == b
    assert not copy['stable'] and copy['baseReleaseId'] == c
    arm_risk(lab)
    check_risk(lab, c)
    current = read(lab, releaseId=c)
    assert current['stableReleaseId'] == b and current['previousStableReleaseId'] == a
    assert current['version']['latestExperiment']['status'] == 'rolled_back'
    assert not current['version']['stable'] and current['experiments'][0]['activeBps'] == 0
    # 旧库缺失报告或只替换了冻结正文，不能误用后续回归或当前阶段补齐。
    mutate(lab, f"UPDATE quality_reports SET doc=json_remove(doc,'$.report.reportDigest') WHERE id='{gate['reportId']}'")
    mutate(lab, f"UPDATE quality_reports SET doc=json_set(doc,'$.report.decision','hold') WHERE id='{stage['reportId']}'")
    after = read(lab, releaseId=c)
    assert all(not v['reportVerified'] and 'reportSummary' not in v for v in after['experiments'][0]['approvals'])


def evidence(lab):
    gate = qualified(lab)
    release = gate['releaseId']
    source = read(lab, releaseId=release)['version']
    item = source['latestBatch']['gate']
    assert item['eligible'] and not item['stale'] and 'changeCoverage' in item
    assert item['changeCount'] >= item['coverageCount'] >= 0
    # 旧版本没有 sourceKind/candidateId，按同一 Agent 的候选映射恢复。
    mutate(lab, f"UPDATE quality_releases SET doc=json_remove(doc,'$.sourceKind','$.candidateId','$.repairId') WHERE id='{release}'")
    item = read(lab, sourceKind='repair')['items'][0]
    assert item['candidateId'] == source['candidateId'] and item['repairId'] == source['repairId']
    assert item['latestBatch']['gate']['eligible']
    mutate(lab, f"UPDATE quality_cases SET doc=json_set(doc,'$.contentExpired',1) WHERE parent_id='{gate['batchId']}'")
    expired = read(lab, releaseId=release)['version']['latestBatch']['gate']
    assert expired['stale'] and not expired['eligible'] and '保存期' in expired['reason']


def access(lab):
    other = lab.new_agent()
    foreign = lab.register(other)
    ap = '/agents/' + lab.agent
    lab.call('GET', url(lab, releaseId=foreign), code=404)
    lab.call('GET', url(lab, releaseId=lab.release, compareTo=foreign), code=404)
    assert not read(lab, q=foreign)['items']
    lib, _, _ = library(lab, '受限知识', '需授权')
    old = asset(lab, 'GET', ap)
    cfg = dict(old['config'], libraries=[lib])
    draft = asset(lab, 'PUT', ap, dict(revision=old['revision'], config=cfg))
    preview = lab.call('GET', ap + '/draft-preview')
    envelope = {key: preview[key] for key in ('agentRevision', 'workflowRevision', 'dependencyDigest')}
    built = lab.call('POST', ap + '/draft-candidates', dict(envelope, baseReleaseId=lab.release, reason='版本验收私密说明'))
    hidden = built['releaseId']
    assert read(lab, sourceKind='draft')['items'][0]['releaseId'] == hidden
    asset(lab, 'PUT', ap, dict(revision=draft['revision'], config=old['config']))
    model = asset(lab, 'GET', '/health')['defaultModel']
    admin = Member(lab.rt, enable(lab.rt))

    def guest(name, libraries):
        data = admin.call('POST', '/team/members', dict(name=name, active=True, actions=['view'],
            resources=dict(agents=[lab.agent], models=[model], knowledge=libraries)), 201)
        return Member(lab.rt, data['accessKey'])

    viewer = guest('本库查阅', [lib])
    restricted = guest('无库权限', [])
    route = '/quality' + url(lab)
    Member(lab.rt).call('GET', route, status=401)
    viewer.call('GET', '/quality/agents/' + other + '/versions', status=403)
    viewer.call('GET', route + '?releaseId=' + foreign, status=404)
    viewer.call('GET', route + '?releaseId=' + lab.release + '&compareTo=' + foreign, status=404)
    visible = viewer.call('GET', route + '?releaseId=' + hidden)
    assert not visible['restore']['allowed'] and visible['version']['releaseId'] == hidden
    assert any(x['objectKind'] == 'knowledge' and x['resourceId'] == lib for x in visible['dependencies'])
    assert lib not in json.dumps(restricted.call('GET', route + '?sourceKind=initial'))
    for suffix in ['', '?releaseId=' + hidden, '?releaseId=' + lab.release + '&compareTo=' + hidden]:
        restricted.call('GET', route + suffix, status=403)
    assert foreign not in json.dumps(visible) and other not in json.dumps(visible)


def shared(lab):
    """共享知识回归挂在各自实际受测的发布物上，不能带出其他 Agent 的候选和标识。"""
    lib, _, chunk = library(lab, '共享版本验证', '旧内容')
    owners = {}
    for title in ['另一引用方', '修订发起方']:
        lab.agent = lab.new_agent(dict(name=title, libraries=[lib]))
        lab.release = lab.register(lab.agent)
        owners[lab.agent] = lab.release
        publish(lab)
    policy(lab, repairMode='auto', gates=[dict(itemId='refund', mode='must')])
    lab.model.answers['回归评测'] = dict(scores=[dict(itemId='refund', status='pass', reason='隔离核对')])
    task, path, check = impact(lab, create(lab, edit(lib, chunk, '联合复核的新内容')))
    assert check['canPublish'] and len(check['batchIds']) == 2
    for agent, release in owners.items():
        lab.agent = agent
        result = read(lab, releaseId=release)
        assert result['batchCount'] == 1
        batch = result['batches'][0]
        assert batch['impactId'] == check['impactId']
        gate = batch['gate']
        assert gate['decision'] == 'pass' and not gate['eligible'] and '共享' in gate['reason']
        proof = lab.call('GET', '/gates/' + gate['gateId'])
        assert proof['releaseId'] == release and proof['impactId'] == batch['impactId']
        assert proof['batchId'] == batch['batchId']
        assert task['candidateId'] not in json.dumps(result)
        assert all(k not in json.dumps(result) and v not in json.dumps(result)
                   for k, v in owners.items() if k != agent)
    published(lab, path, check)
    assert read(lab, releaseId=lab.release)['batches'][0]['gate']['stale']


def pagination(lab):
    """万条同一毫秒，翻页间追加新版本。大字段不能出现在摘要，也不能改变游标指向。"""
    gate = qualified(lab)
    base, selected = lab.release, gate['releaseId']
    assert all(str(UUID(key)) == key for key in (lab.agent, base, selected, gate['candidateId']))
    count, ts = 10013, int(time() * 1000) + 60000
    prefix = '99999999-1111-4411-8111-'
    def release(n):
        return prefix + f'{n:012d}'
    if getattr(lab.rt, 'mydb', None):
        assert lab.rt.mydb.startswith('qa_')
        dbsql(f"""
            SET SESSION cte_max_recursion_depth={count + 2};
            INSERT INTO quality_releases(id,agent_id,parent_id,state,revision,created_ms,updated_ms,doc)
            WITH RECURSIVE seq(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM seq WHERE n<{count}),
                 ids AS (SELECT n,CONCAT('{prefix}',LPAD(n,12,'0')) AS rid FROM seq)
            SELECT rid,'{lab.agent}','{base}','candidate',1,{ts},{ts},
                   JSON_OBJECT('id',rid,'agentId','{lab.agent}','releaseId',rid,'baseReleaseId','{base}',
                               'workflowRevision',n,'sourceKind','draft','graph',JSON_OBJECT('payload',REPEAT('z',1024)))
              FROM ids ORDER BY n
        """, lab.rt.mydb)
    else:
        def rows():
            for n in range(1, count + 1):
                doc = dict(id=release(n), agentId=lab.agent, releaseId=release(n), baseReleaseId=base,
                           sourceKind='draft', workflowRevision=n, graph=dict(payload='z' * 1024))
                yield (release(n), lab.agent, base, ts, ts, json.dumps(doc))

        with closing(sqlite3.connect(lab.rt.dir / 'workflows.sqlite3')) as conn, conn:
            conn.executemany("INSERT INTO quality_releases VALUES(?,?,?,'candidate',1,?,?,?)", rows())

    def page_ids(page):
        assert 'z' * 64 not in json.dumps(page) and len(json.dumps(page)) < 40000
        return [r['releaseId'] for r in page['items']]

    started = perf_counter()
    first = read(lab)
    assert page_ids(first) == [release(i) for i in range(count, count - 12, -1)]
    assert first['nextCursor']
    newer = release(count + 1)
    doc = dict(id=newer, agentId=lab.agent, releaseId=newer, baseReleaseId=base, sourceKind='draft')
    mutate(lab, f"""INSERT INTO quality_releases(id,agent_id,parent_id,state,revision,created_ms,updated_ms,doc)
        VALUES('{newer}','{lab.agent}','{base}','candidate',1,{ts},{ts},'{json.dumps(doc)}')""")
    second = read(lab, cursor=first['nextCursor'], limit=50)
    assert page_ids(second) == [release(i) for i in range(count - 12, count - 62, -1)]
    assert page_ids(read(lab, q=release(1).upper())) == [release(1)]
    match = read(lab, sourceKind='draft', q=release(10)[:-1])
    assert not match['nextCursor'] and page_ids(match) == [release(i) for i in range(19, 9, -1)]
    assert page_ids(read(lab, sourceKind='repair')) == [selected]
    assert page_ids(read(lab, sourceKind='draft', limit=1)) == [newer]
    print('万条目录 6 次读取共 %.2f 秒' % (perf_counter() - started), flush=True)
    for query in [dict(q='_%'), dict(sourceKind='foreign'), dict(limit=0), dict(limit=51), dict(limit='x'),
                  dict(cursor='bad'), dict(cursor=first['nextCursor'], sourceKind='draft'),
                  dict(cursor=first['nextCursor'], q=prefix)]:
        lab.call('GET', url(lab, **query), code=400)
    other = lab.new_agent()
    lab.call('GET', url(lab, cursor=first['nextCursor']).replace(lab.agent, other), code=400)
    # 批次和实验的详情只给最近记录，旧页面仍能按该版本找到其余记录。
    for table in ['experiments', 'batches']:
        values = []
        for n in range(16):
            key = uid()
            obj = dict(id=key, agentId=lab.agent, createdAt=stamp(), status='cancelled',
                       baselineReleaseId=base, candidateId=gate['candidateId'])
            if table == 'experiments':
                obj.update(experimentId=key, candidateReleaseId=selected, activeBps=0)
                parent = lab.agent
            else:
                obj.update(batchId=key, releaseId=selected)
                parent = gate['candidateId']
            values.append(f"('{key}','{lab.agent}','{parent}','cancelled',1,{ts},{ts},'{json.dumps(obj)}')")
        mutate(lab, f"INSERT INTO quality_{table}(id,agent_id,parent_id,state,revision,created_ms,updated_ms,doc) VALUES "
               + ','.join(values))
    readback = read(lab, releaseId=selected)
    assert readback['experimentCount'] == 16 and readback['batchCount'] == 17
    assert len(readback['experiments']) == len(readback['batches']) == 12
    for path, name, expected in [('experiments', 'experimentFilter', 16), ('replays', 'batchFilter', 17)]:
        query = urlencode(dict(agentId=lab.agent, **readback[name]))
        assert len(lab.call('GET', '/' + path + '?' + query)['items']) == expected
        unrelated = urlencode(dict(agentId=lab.agent, **{k: base for k in readback[name]}))
        assert not lab.call('GET', '/' + path + '?' + unrelated)['items']


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mysql', action='store_true')
    parser.add_argument('cases', nargs='*')
    args = parser.parse_args()
    checks = {case.__name__: case for case in [timeline, evidence, access, pagination, shared]}
    with temporary_mysql() if args.mysql else nullcontext():
        for name in args.cases or checks:
            with Lab() as fixture:
                assert fixture.rt.port not in (8080, 18080)
                checks[name](fixture)
            print('通过', name, 'MySQL' if args.mysql else 'SQLite', flush=True)

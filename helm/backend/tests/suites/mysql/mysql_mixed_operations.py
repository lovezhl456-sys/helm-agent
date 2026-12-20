"""一次性 MySQL 8.4 混合验收。仅用 Lab 的签名源、回环模型、独立成员与临时数据库。"""
from collections import Counter
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from datetime import datetime
import json
from threading import Barrier
from time import perf_counter
from urllib.parse import urlencode

from tests.support.agent_workspace import graph
from tests.support.catalog.team_keys import key
from tests.support.mysql_support import dbsql, temporary_mysql
from tests.support.mysql.stage import percentiles, seed
from tests.support.identity import stamp, uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.standards import policy
from tests.support.quality.outcomes import event, inject_call
from tests.support.quality.experiments import approve, create, effect, upstream
from tests.support.runtime_support import TERMINAL, await_value
from tests.support.team import Member, enable


BASE = '/catalog/functions'
CATEGORIES = BASE + '/categories'
SENDERS = 2
ROUNDS = 12
PER_ROUND = 10
ADMISSIONS = ROUNDS * PER_ROUND


def category(n):
    return f'20000000-0000-4000-8000-{n:012d}'


def seed_catalog(sql):
    # 两个根目录、3 层待移动子树和 9,996 个旁支。前 9,998 个函数直属根 1，其余三个分属子树。
    sql(f"""
        SET SESSION cte_max_recursion_depth=10001;
        CREATE TEMPORARY TABLE samples AS
        WITH RECURSIVE nums(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM nums WHERE n<10001)
        SELECT n, CONCAT('10000000-0000-4000-8000-',LPAD(n,12,'0')) fid,
               CONCAT('20000000-0000-4000-8000-',LPAD(n,12,'0')) cid,
               CONCAT('分类',LPAD(n,5,'0')) cname, CONCAT('函数',LPAD(n,5,'0')) fname FROM nums;
        START TRANSACTION;
        INSERT INTO functions(id,name,revision,draft) SELECT fid,fname,1,'{{}}' FROM samples;
        INSERT INTO catalog_categories(id,resource_kind,display_name,name_key)
            SELECT cid,'function',cname,cname FROM samples;
        UPDATE catalog_categories SET parent_id='{category(1)}' WHERE id='{category(3)}';
        UPDATE catalog_categories SET parent_id='{category(3)}' WHERE id='{category(4)}';
        UPDATE catalog_categories SET parent_id='{category(4)}' WHERE id='{category(5)}';
        INSERT INTO catalog_category_paths
            WITH RECURSIVE paths(a,b,d) AS (
                SELECT id,id,0 FROM catalog_categories WHERE resource_kind='function'
                UNION ALL SELECT p.a,c.id,p.d+1 FROM paths p
                    JOIN catalog_categories c ON c.resource_kind='function' AND c.parent_id=p.b)
            SELECT 'function',a,b,d FROM paths;
        INSERT INTO catalog_resources(resource_kind,resource_id,category_id,function_id,display_name,name_key)
            SELECT 'function',fid,CASE n WHEN 9999 THEN '{category(3)}' WHEN 10000 THEN '{category(4)}'
                WHEN 10001 THEN '{category(5)}' ELSE '{category(1)}' END,fid,fname,fname FROM samples;
        UPDATE catalog_tree_versions SET tree_revision=tree_revision+1 WHERE resource_kind='function';
        COMMIT;
        ANALYZE TABLE functions,catalog_categories,catalog_category_paths,catalog_resources;
    """)
    # 终态相同无法证明没有整树重写。记录本次隔离数据的每一次增删改，逐行比对。
    sql("""CREATE TABLE path_writes(op CHAR(1), a VARCHAR(191), b VARCHAR(191), d INT);
        CREATE TRIGGER log_delete AFTER DELETE ON catalog_category_paths FOR EACH ROW
            INSERT INTO path_writes VALUES('D',OLD.ancestor_id,OLD.descendant_id,OLD.depth);
        CREATE TRIGGER log_insert AFTER INSERT ON catalog_category_paths FOR EACH ROW
            INSERT INTO path_writes VALUES('I',NEW.ancestor_id,NEW.descendant_id,NEW.depth);
        CREATE TRIGGER log_update AFTER UPDATE ON catalog_category_paths FOR EACH ROW
            INSERT INTO path_writes VALUES('U',NEW.ancestor_id,NEW.descendant_id,NEW.depth);
    """)


def page(actor, token='start', status=200, number=201):
    query = urlencode(dict(category=category(1), sort='id', size=50, page=number, snapshot=token))
    return actor.call('GET', BASE + '/items?' + query, status=status)


def deleted_snapshots(actor):
    # 未在当前页的成员被删除，也必须在第一页失效。删除非成员时保留整份快照。
    for kind, path in [('workflows', '/workflows'), ('knowledge', '/knowledge-bases')]:
        def lookup(token='start', status=200):
            options = urlencode(dict(q='删除范围', page=1, size=1, sort='name', snapshot=token))
            return actor.call('GET', f'/catalog/{kind}/items?' + options, status=status)

        ids = []
        for name in ['删除范围A', '删除范围B', '其他范围']:
            data = dict(name=name) if kind == 'knowledge' else dict(graph=graph(name, '完成'))
            ids.append(actor.call('POST', path, data, 201)['id'])
        first = lookup()
        assert first['total'] == 2 and [r['id'] for r in first['items']] == ids[:1]
        token = first['snapshot']
        actor.call('DELETE', path + '/' + ids[2], dict(revision=1))
        assert lookup(token)['total'] == 2
        actor.call('DELETE', path + '/' + ids[1], dict(revision=1))
        assert lookup(token, 409)['error']['code'] == 'PAGE_EXPIRED'
        assert lookup()['total'] == 1


def timed(samples, callback, *args, **kwargs):
    start = perf_counter()
    result = callback(*args, **kwargs)
    samples.append((perf_counter() - start) * 1000)
    return result


def measure(samples):
    return dict(samples=len(samples), **percentiles(samples), max=round(max(samples), 2))


def run():
    with temporary_mysql(), Lab() as lab:
        rt = lab.rt
        assert rt.mydb.startswith('qa_') and rt.port not in (8080, 18080, 8794)
        deleted_snapshots(Member(rt))

        def sql(query):
            return dbsql(query, rt.mydb).strip()

        def inspected(turn):
            statement = f"SELECT COUNT(*) FROM quality_inspection_turns WHERE id='{turn['runId']}'"
            await_value(lambda: sql(statement), lambda n: n == '1', timeout=30)

        metrics = [dict(metricId='successRate', sampleUnit='session', absoluteLimit=95),
                   dict(metricId='resolutionRate', sampleUnit='operation', actionType='refund', absoluteLimit=95)]
        exp, gate = create(lab, stages=[dict(targetBps=5000, metrics=metrics), dict(targetBps=10000)])
        lab.model.answers['工作流归因'] = dict(rootCause=dict(summary='无证据修改工作流'), changes=[])
        initial = approve(lab, exp)
        effect(lab, exp, initial, 1)
        seed(lab, exp, initial['stageId'], gate['releaseId'])
        pending = approve(lab, exp)
        # 在审批以后才发生的业务修正，须使尚未生效的申请失效。
        policy(lab, repairMode='confirm', outcomeMappings=[dict(
            actionType='refund', targetId='fixture-refund', operationIdPath='operationId', statusPath='status',
            allowedSources=['node', 'callback'], statusMap={'accepted': 'pending', 'credited': 'succeeded', 'refused': 'failed'}
        )], riskRules=[dict(itemId='refund', evidenceType='metric', action='rollback',
                           condition=dict(field='resolutionRate', operator='lt', value=100, minCount=5001, windowSec=3600))])
        callback = f'/agents/{lab.agent}/outcome-events'
        early = lab.turn(session=uid(), **upstream(exp, 'B'))
        lab.wait(early['runId'])
        inspected(early)
        inject_call(lab, early, 'mixed-refund')
        lab.call('POST', callback, event('mixed-refund', 'credited', 2), source=True)
        state_query = f"SELECT state FROM quality_outcomes WHERE parent_id='{early['runId']}'"
        await_value(lambda: sql(state_query), lambda status: status == 'succeeded')

        owner = Member(rt, enable(rt))
        seed_catalog(sql)
        grants = dict(resources={'functions': ['*'], 'models': ['*'], 'agents': [lab.agent]}, active=True, actions=['view', 'edit'])
        first = owner.call('POST', '/team/members', dict(grants, name='混合编排'), 201)
        second = owner.call('POST', '/team/members', dict(grants, name='混合筛选'), 201)
        editor = Member(rt, first['accessKey'])
        reader = Member(rt, second['accessKey'])
        reader.call('GET', '/operations', status=403)
        original = page(reader)
        assert original['page'] == 201 and original['total'] == 10001
        assert [r['id'] for r in original['items']] == [key(10001)]
        token = original['snapshot']
        assert page(editor, token, 409)['error']['code'] == 'PAGE_EXPIRED'
        # 重启后的首个 B 请求会从库中预读成功回执，接着再进行并发更正。
        warm = lab.turn(session=uid(), **upstream(exp, 'B'))
        inspected(warm)
        experiment = '/quality/experiments/' + exp
        current = reader.call('GET', experiment)
        assert current['status'] == 'pending_effect' and current['activeBps'] == 5000, current['status']
        business = next(m for m in current['recommendation']['metrics'] if m['metricId'] == 'resolutionRate')
        assert business['bSamples'] == 5001 and business['b'] == 100, business

        def complete(rid):
            state = await_value(lambda: reader.call('GET', '/quality/requests/' + rid)['request']['status'],
                                lambda status: status in TERMINAL, timeout=30)
            assert state == 'succeeded', state

        # 前十轮保留完整分流，每轮两路受理、改名和翻页同时开始。第十一轮并发移动和修正，
        # 第十二轮收到停流证据后才开始，确保 100 次常态样本、过渡样本及停流后的样本分开计时。
        phase = Barrier(SENDERS + 3, timeout=30)
        active, transition, stable = [], [], []
        retries, renames, moves, catalog, resource, callbacks = ([] for _ in range(6))
        before = owner.call('GET', '/operations')
        model_offset = len(lab.model.posts)

        def traffic(worker):
            # 固定并发闭环，统计首次受理 RTT。重试复用原签名载荷和幂等键，另计其耗时。
            accepted = []
            for n in range(worker, ADMISSIONS, SENDERS):
                if n % PER_ROUND == worker:
                    phase.wait()
                stage = n // PER_ROUND
                path = f'/agents/{lab.agent}/sessions/{uid()}/turns'
                body = dict(channel='support', message=f'隔离受理 {n}', turnId=uid(), occurredAt=stamp(), **upstream(exp, 'A'))
                args = ('POST', path, body, 202, uid(), True)
                samples = active if stage < ROUNDS - 2 else (transition if stage == ROUNDS - 2 else stable)
                turn = timed(samples, lab.call, *args)
                assert turn['releaseId'] == lab.release
                if samples is active:
                    assert turn['assignment']['arm'] == 'A'
                if samples is stable:
                    assert not turn['assignment'].get('experimentId')
                if n % 5 == 0:
                    assert timed(retries, lab.call, *args)['runId'] == turn['runId']
                complete(turn['runId'])
                accepted.append(turn['runId'])
            return accepted

        def mutate():
            endpoint = CATEGORIES + '/' + category(3)
            for i in range(2 * ROUNDS):
                if i % 2 == 0:
                    phase.wait()
                info = editor.call('GET', endpoint)
                assert info['resourceCount'] == 3 and info['descendantCount'] == 2
                update = dict(name=f'分类00003-{i}', parentId=info['parentId'], revision=info['revision'],
                              impactKey=info['impactKey'])
                timed(renames, editor.call, 'PUT', endpoint, update)
                if i == 2 * (ROUNDS - 2):
                    assert sql('SELECT COUNT(*) FROM path_writes') == '0'
                    info = editor.call('GET', endpoint)
                    move = dict(name=info['name'], parentId=category(2), revision=info['revision'], impactKey=info['impactKey'])
                    timed(moves, editor.call, 'PUT', endpoint, move)

        def lookup():
            url = CATEGORIES + '?' + urlencode(dict(counts='true', q='分类', page=201, size=50))
            for i in range(2 * ROUNDS):
                if i % 2 == 0:
                    phase.wait()
                data = timed(catalog, reader.call, 'GET', url)
                assert not data['more'] and [r['id'] for r in data['items']] == [category(10001)]
                assert data['totalCount'] == 10001
                rows = timed(resource, page, reader, token)
                assert rows['total'] == 10001 and [r['id'] for r in rows['items']] == [key(10001)]

        def correct():
            for _ in range(ROUNDS - 1):
                phase.wait()
            update = event('mixed-refund', 'refused', 3)
            start = perf_counter()
            result = timed(callbacks, lab.call, 'POST', callback, update, source=True)
            assert result['status'] == 'failed', result
            # 这次回执所属请求本来就启用了风险规则，修正事务内应当直接停流，无需另一条 B 组消息。
            assert sql(f"SELECT state FROM quality_experiments WHERE id='{exp}'") == 'rolled_back'
            observed = round(1000 * (perf_counter() - start), 2)
            recovery = lab.turn(session=uid(), **upstream(exp, 'B'))
            assert recovery['releaseId'] == lab.release
            complete(recovery['runId'])
            restored_ms = round(1000 * (perf_counter() - start), 2)
            assert lab.call('POST', callback, update, source=True)['duplicate']
            phase.wait()
            return recovery['runId'], observed, restored_ms

        with ThreadPoolExecutor(SENDERS + 3) as pool:
            send = [pool.submit(traffic, i) for i in range(SENDERS)]
            editing, browsing, late = [pool.submit(fn) for fn in (mutate, lookup, correct)]
            done, _ = wait([*send, editing, browsing, late], return_when=FIRST_EXCEPTION)
            for task in done:
                if task.exception():
                    phase.abort()
                    task.result()
            accepted = [rid for task in send for rid in task.result()]
            restored, observed_ms, restored_ms = late.result()

        # 审计路径修改。只有根 1 → 三个后代的删除与根 2 → 三个后代的插入。
        changes = sql('SELECT op,a,b,d FROM path_writes ORDER BY op,b').splitlines()
        expected = [f'{op}\t{category(root)}\t{category(i)}\t{i-2}' for op, root in [('D', 1), ('I', 2)] for i in (3, 4, 5)]
        assert changes == expected, (len(changes), changes[:10])
        assert page(reader, token)['items'][0]['path'] == f'分类00002 / 分类00003-{2 * ROUNDS - 1} / 分类00004 / 分类00005'
        fresh = page(reader)
        assert fresh['total'] == 9998 and fresh['page'] == 200 and fresh['items'][-1]['id'] == key(9998)
        # 用新旧账号验证不能转交快照，不能通过翻页绕过撤权。
        limited = {'functions': [key(1), key(2)]}
        owner.call('PUT', '/team/members/' + second['id'], dict(grants, name='混合筛选', revision=second['revision'], resources=limited))
        page(reader, token, 401)
        limited_reader = Member(rt, second['accessKey'])
        for old in (token, fresh['snapshot']):
            assert page(limited_reader, old, 409)['error']['code'] == 'PAGE_EXPIRED'
        assert [r['id'] for r in page(limited_reader)['items']] == limited['functions']
        limited_reader.call('GET', '/functions/' + key(9998), status=403)
        summary = editor.call('GET', experiment)
        assert summary['status'] == 'rolled_back' and summary['activeBps'] == 0 and summary['postRollbackExposures'] == 0
        assert summary['rollback']['runId'] == early['runId']
        assert next(a for a in summary['approvals'] if a['approvalId'] == pending['approvalId'])['status'] == 'invalidated'
        risk = sql(f"""
            SELECT o.updated_ms,f.doc->>'$.observations[0].observedAt',k.doc->>'$.effectiveMs'
            FROM quality_outcomes o JOIN quality_findings f ON f.run_id=o.parent_id
            JOIN quality_rollbacks k ON k.parent_id='{exp}' AND k.doc->>'$.riskEventId'=f.id
            WHERE o.parent_id='{early['runId']}' AND o.state='failed'
        """)
        updated, stamp_iso, effective = risk.split()
        found = round(datetime.fromisoformat(stamp_iso.replace('Z', '+00:00')).timestamp() * 1000)
        changed, stopped = int(updated), int(effective)
        assert changed <= found <= stopped

        ids = accepted + [restored]
        assert len(set(ids)) == ADMISSIONS + 1
        in_ids = ','.join(f"'{rid}'" for rid in ids)
        # 逐一比对发送内容及出现次数。风险修正额外产生的一次后台归因单列，不计入工作流派发。
        rows = sql(f"SELECT run_id,HEX(request_json) FROM model_calls WHERE run_id IN ({in_ids}) AND status='succeeded'")
        calls = [line.split() for line in rows.splitlines()]
        assert {rid for rid, _ in calls} == set(ids)
        expected = Counter(json.dumps(json.loads(bytes.fromhex(raw)), sort_keys=True) for _, raw in calls)
        posts = lab.model.posts[model_offset:]
        attributed = [p for p in posts if p['messages'][0]['content'].startswith('工作流归因')]
        assert len(attributed) == 1 and early['runId'] in attributed[0]['messages'][-1]['content']
        delivered = Counter(json.dumps(p, sort_keys=True) for p in posts if p not in attributed)
        assert delivered == expected, (len(calls), len(posts), len(attributed))
        after = owner.call('GET', '/operations')
        assert after['database']['writer'] == 'serving'
        assert after['database']['epoch'] == before['database']['epoch']
        assert after['database']['lockTimeouts'] == after['database']['poolTimeouts'] == 0
        assert after['dependencies']['inputSources'] == 1
        assert after['lastDay']['onlineAccepted'] - before['lastDay']['onlineAccepted'] == len(ids)
        assert before['lastDay']['exposures'] == 10002
        exposed = int(sql(f"SELECT COUNT(*) FROM quality_exposures WHERE parent_id='{exp}' AND arm IN ('A','B')"))
        assert exposed == after['lastDay']['exposures'], (exposed, after['lastDay'])
        assert 10002 + len(active) <= exposed <= 10002 + len(active) + len(transition)
        online = after['capacity']['online']
        assert online['rejected'] == online['total'] == 0
        assert 'agents' not in online and 'overdueRuns' not in online
        return dict(backend='mysql', assignments=10000, exposures=10000, categories=10001, functions=10001,
                    concurrentSenders=SENDERS, activeAdmissionMs=measure(active), transitionAdmissionMs=measure(transition),
                    stableAdmissionMs=measure(stable), repeatedAdmissionMs=measure(retries),
                    renameMs=measure(renames), moveMs=measure(moves), categoryPage201Ms=measure(catalog),
                    snapshotPage201Ms=measure(resource), pathWrites=len(changes), refreshedPage=200, revokedVisible=2,
                    nonPageDeletion=['workflow', 'knowledge'],
                    correctedReceiptMs=round(callbacks[0], 2), callbackToRollbackObservedMs=observed_ms,
                    correctedToRollbackMs=stopped-changed,
                    findingToRollbackMs=stopped-found, callbackToStableCompletionObservedMs=restored_ms,
                    totalGroupExposures=exposed, postRollbackExposures=0, pendingApproval='invalidated',
                    modelPosts=len(calls), attributionPosts=len(attributed), duplicateDispatches=sum((delivered - expected).values()),
                    queueMs=online['queueMs'], executionMs=online['executionMs'],
                    database={k: after['database'][k] for k in ('lockWaitMs', 'writeMs', 'lockTimeouts', 'poolTimeouts')})


if __name__ == '__main__':
    print(json.dumps(run(), ensure_ascii=False))

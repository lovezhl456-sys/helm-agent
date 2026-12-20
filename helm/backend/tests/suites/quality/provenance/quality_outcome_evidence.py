"""业务补查的正反对照，所有业务号和 HTTP 回执均为本地替身。"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.standards import policy
from tests.support.quality.outcomes import event, inject_call
from tests.support.runtime_support import await_value


def run():
    reads = []
    entered, resume = threading.Event(), threading.Event()
    response = dict(operationId='REFUND-1', status='credited')

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            reads.append(parse_qs(urlsplit(self.path).query))
            entered.set()
            resume.wait(timeout=10)
            raw = json.dumps(response).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server, Lab() as lab:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        resume.set()
        endpoint = 'http://127.0.0.1:%d/receipt' % server.server_port
        assert lab.rt.port not in (8080, 18080)
        policy_url = '/agents/' + lab.agent + '/policy'
        callback = '/agents/' + lab.agent + '/outcome-events'
        defaults = dict(actionType='refund', targetId='fixture-refund', operationIdPath='operationId',
                        statusPath='status', intervalSec=90, deadlineSec=120,
                        statusMap=dict(accepted='pending', credited='succeeded', refused='failed'),
                        allowedSources=['node', 'query', 'callback'])

        def asset(inputs=True, outputs=True, name='operationId', echo='operationId', status='status', method='GET'):
            api_id = uid()
            ins = [dict(name=name, type='string', target='op', **{'in': 'query'})] if inputs else []
            outs = [dict(name='status', type='string', path=status)]
            if outputs:
                outs.append(dict(name=echo, type='string', path='operationId', required=False))
            cfg = dict(name='回执' + uid(), method=method, auth=dict(mode='none'), url=endpoint,
                       inputs=ins, outputs=outs)
            code, data = lab.rt.api('POST', '/http-apis', dict(id=api_id, definition=cfg))
            assert code == 201, data
            return {**defaults, 'queryApiId': api_id, 'queryApiRevision': data['revision']}

        def rejected(rule):
            previous = lab.call('GET', policy_url)
            error = lab.call('PUT', policy_url, dict(expectedRevision=previous['revision'],
                             sections=dict(outcomeMappings=[rule])), code=422)['error']
            assert error['code'] in ('MAPPING_INVALID', 'UNSAFE_TARGET'), error
            assert previous['revision'] == lab.call('GET', policy_url)['revision']

        def start(op):
            turn = lab.turn(session=uid())
            lab.wait(turn['runId'])
            inject_call(lab, turn, op)
            url = '/outcomes?agentId=' + lab.agent + '&runId=' + turn['runId']

            def get():
                rows = lab.call('GET', url)['items']
                assert len(rows) <= 1
                return rows[0] if rows else None

            pending = await_value(get, bool)
            assert pending['status'] == 'pending'
            return get, '/outcomes/' + pending['outcomeId'] + '/queries'

        def query(get, path):
            row = get()
            reply = lab.call('POST', path, dict(expectedRevision=row['revision'], reason='隔离核验'))
            return reply['queryId']

        def receipt(get, ref):
            row = await_value(get, lambda x: any(e['eventId'] == ref for e in x['events']))
            records = [e for e in row['events'] if e['eventId'] == ref and e['source'] == 'query']
            assert len(records) == 1
            return row, records[0]

        valid = asset()
        policy(lab, outcomeMappings=[valid])
        invalid = asset(False, False)
        for bad in (invalid, asset(False), asset(outputs=False), asset(method='HEAD'),
                    asset(status='/operationId'), dict(valid, queryInputMapping={'operationId': 'runId'}),
                    dict(valid, queryInputMapping={'other': 'operationId'})):
            rejected(bad)

        # 评审原例 REFUND-2 / 3 的无编号映射不能再保存。旧库中的同类映射也不能绕过派发校验。
        for operation in ('REFUND-2', 'REFUND-3'):
            get, path = start(operation)
            old = get()
            lab.edit("UPDATE quality_outcomes SET doc=json_set(doc,'$.mapping',json(?)) WHERE id=?",
                     (json.dumps(invalid), old['id']))
            lab.call('POST', path, dict(expectedRevision=old['revision']), code=422)
            lab.edit("UPDATE quality_outcomes SET doc=json_set(doc,'$.dueMs',0) WHERE id=?", (old['id'],))
            saved = await_value(get, lambda x: any(e['source'] == 'query' for e in x['events']))
            refused = next(e for e in saved['events'] if e['source'] == 'query')
            assert saved['status'] == 'pending' and refused['status'] == 'unknown' and refused['reason']
            assert refused['payload']['error']['code'] == 'MAPPING_INVALID'
        assert reads == []

        for operation in ('REFUND-4', 'REFUND-1'):
            get, path = start(operation)
            saved, check = receipt(get, query(get, path))
            assert reads[-1] == {'op': [operation]} and check['returnedOperationId'] == 'REFUND-1'
            assert check['payload']['response']['operationId'] == 'REFUND-1'
            assert check['queryApiId'] == valid['queryApiId'] and check['queryApiRevision'] == 1
            if operation == 'REFUND-4':
                assert saved['status'] == 'pending' and check['status'] == 'unknown'
                assert '不一致' in check['reason'] and not saved.get('evidenceId')
            else:
                assert saved['status'] == check['status'] == 'succeeded'
                assert saved['evidenceId'] == check['recordId']

        aliased = asset(name='requestNumber', echo='externalId')
        rejected(aliased)
        configured = dict(aliased, queryInputMapping={'requestNumber': 'operationId'},
                          queryOperationIdField='externalId', queryStatusField='status')
        policy(lab, outcomeMappings=[configured])
        get, path = start('R-ALIAS')
        for blank in (None, '', '  '):
            if blank is None:
                response.pop('operationId')
            else:
                response['operationId'] = blank
            saved, check = receipt(get, query(get, path))
            assert saved['status'] == 'pending' and check['status'] == 'unknown'
            assert '操作号' in check['reason'] and reads[-1] == {'op': ['R-ALIAS']}
        response.update(operationId='R-ALIAS')
        assert receipt(get, query(get, path))[0]['status'] == 'succeeded'

        # 更早派出的查询迟于终态回传到达，不能覆盖终态，也不能丢掉原始回执。
        get, path = start('R-LATE')
        response.update(operationId='R-LATE')
        entered.clear()
        resume.clear()
        try:
            request = query(get, path)
            assert entered.wait(6)
            for supplied in ('', 'R-OTHER', None):
                lab.call('POST', callback, event('R-LATE', 'refused', 2,
                         payload=dict(operationId=supplied, status='refused')), source=True, code=422)
            real = event('R-LATE', 'refused', 3, payload=dict(operationId='R-LATE', status='refused'))
            assert not lab.call('POST', callback, real, source=True)['duplicate']
            assert lab.call('POST', callback, real, source=True)['duplicate']
        finally:
            resume.set()
        saved, check = receipt(get, request)
        assert saved['status'] == 'failed' and check['status'] == 'unknown' and check['late']
        assert check['payload']['response']['status'] == 'credited' and '终态' in check['reason']
        assert len([e for e in saved['events'] if e['source'] == 'callback']) == 1
        assert len([r for r in lab.call('GET', '/outcomes?agentId=' + lab.agent)['items']
                    if r['operationId'] == 'R-LATE']) == 1
        server.shutdown()
        print('四笔退款仅 REFUND-1 成功，旧映射未派发。编号缺失、空值、错号、显式别名、重复及迟到回传均通过。')


if __name__ == '__main__':
    run()

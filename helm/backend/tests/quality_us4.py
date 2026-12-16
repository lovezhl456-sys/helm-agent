"""009 修复单验收，始终在 Lab 私有目录运行。"""
import json
import pathlib
import time
from quality_support import Lab, uid

FIXTURES = pathlib.Path(__file__).with_name("fixtures") / "quality"
CHANGES = json.loads((FIXTURES / "changes.json").read_text())


def until(lab, path, states, timeout=35):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        row = lab.call("GET", path)
        if row["status"] in states:
            return row
        if row["status"] in {"failed", "cancelled", "rejected"}:
            raise AssertionError((path, row.get("error"), row.get("status")))
        time.sleep(.1)
    raise AssertionError((path, "timeout", row.get("status")))


def configure(lab, **sections):
    url = f"/agents/{lab.agent}/policy"
    policy = lab.call("GET", url)
    return lab.call("PUT", url, {"expectedRevision": policy["revision"], "sections": sections})


def create(lab, patch, **extra):
    return lab.call("POST", f"/agents/{lab.agent}/repairs", {
        "baseReleaseId": lab.release, "dependencySelection": patch, **extra})


def decision(lab, repair, approve=True, **extra):
    return lab.call("POST", "/repairs/" + repair["repairId"] + "/decisions", {
        "expectedRevision": repair["revision"], "proposalDigest": repair["proposalDigest"],
        "decision": "approve" if approve else "reject", "reason": "隔离验收"}, **extra)


def nine_kinds(lab):
    from authoring_fixture import AuthoringFixture
    from quality_us5 import boot_business
    from quality_us2 import publish
    from functions_acceptance import schema
    tool=AuthoringFixture()
    try:
        f=uid()
        shape=schema({'value':{'type':'integer'}})
        draft={'name':'金额校验','inputSchema':shape,'outputSchema':shape,'code':'def main(inputs): return inputs'}
        status,d=lab.rt.api('POST','/functions',{'id':f,'draft':draft})
        assert status==201,d
        status,d=lab.rt.api('POST','/functions/'+f+'/publish',{'revision':d['revision']})
        assert status==200,d
        write_id,read_id,sandbox,server,wf=boot_business(lab,tool,f)
        publish(lab)
        configure(lab,repairMode='auto',gates=[{'itemId':'refund','mode':'observe'}],
                  replayTargets=[{'resourceId':read_id,'revision':1,'access':'read','sandboxId':sandbox,'sandboxRevision':1}])
        lab.model.answers['回归评测']={'scores':[{'itemId':'refund','status':'pass','reason':'校验可核实'}]}
        def simulator(request):
            if json.loads(request['messages'][-1]['content'])['kind']=='api':
                return {'status':200,'response':{'status':'accepted'}}
            return {'content':[{'type':'text','text':'模拟回执'}],'isError':False}
        lab.model.answers['模拟工具']=simulator
        real=lab.wait(lab.turn('退款')['runId'])
        assert real['request']['status']=='succeeded',real['request']
        assert len(tool.calls)==len(lab.model.writes)==1
        edges={e['route']['kind']:e['id'] for e in real['graph']['edges'] if 'route' in e}
        assert {'rule','intent'}<=set(edges)
        nodes={c['targetId']:c['nodeId'] for c in real['calls']}
        path='/workflows/'+wf['id']
        record=lab.rt.api('GET',path)[1]
        record['graph']['nodes'][1]['config']['template']='已经校验金额'
        status,added=lab.rt.api('POST','/mcp/servers',{'name':'新增校验工具','endpoint':tool.url+'/mcp',
                                'token':'test-mcp-credential','tools':[tool.echo]})
        assert status in (200,201),added
        updated=record['graph']
        updated['nodes'].append({'id':'extra','type':'llm','x':190,'y':0,'config':{
            'modelId':'openai/gpt-6.2-sol','format':'plain','template':'核实 {{question}}',
            'instruction':'流程补充校验','mcpTools':[added['id']+'/echo']}})
        next(e for e in updated['edges'] if e['to']=='out')['to']='extra'
        updated['edges'].append({'id':'validated','from':'extra','to':'out','port':'next'})
        status,new=lab.rt.api('PUT',path,{'graph':record['graph'],'revision':record['revision']})
        assert status==200,new
        proposals=[
            CHANGES[0], CHANGES[1],dict(CHANGES[2],edgeId=edges['intent']),
            dict(CHANGES[3],edgeId=edges['rule']),
            {'objectKind':'workflow','resourceId':wf['id'],'fieldPath':'workflowRevision','after':new['revision']},
            dict(CHANGES[5],nodeId=nodes[read_id],after=[{'name':'count','path':'count','type':'integer'}]),
            dict(CHANGES[6],toolName='echo',resourceId=server['id']),
            dict(CHANGES[7],nodeId=nodes[f],after="def main(inputs): return {'value': inputs['value']+1}"),
            CHANGES[8]]
        def stable():
            return lab.sql('SELECT doc FROM quality_releases WHERE id=?',(lab.release,))[0][0]
        original=stable()
        jobs=[(patch,create(lab,patch)) for patch in proposals]
        built={}
        for patch,job in jobs:
            kind=patch['objectKind']
            row=until(lab,'/repairs/'+job['repairId'],{'completed'})
            candidate=lab.call('GET','/candidates/'+row['candidateId'])
            assert candidate['releaseId']!=lab.release and candidate['validation']['valid'],kind
            assert len(candidate['changes'])==1 and candidate['changes'][0]['objectKind']==kind
            assert candidate['changes'][0]['nodeId'] and candidate['changes'][0]['sourceRevision']>0
            assert 'test-mcp-credential' not in json.dumps(candidate)
            batch_path='/replays/'+row['lastBatchId']
            summary=lab.call('GET',batch_path)
            detail=lab.call('GET',batch_path+'/cases/'+summary['cases'][0]['caseId'])
            for side in ('baseline','candidate'):
                assert not detail[side].get('error'),(kind,side,detail[side].get('error'))
            if kind=='workflow':
                flow_calls=detail['candidate']['decisions']
                assert any(x['targetId']==added['id']+'/echo' and x['resultSource']=='simulated' for x in flow_calls),kind
                private=json.loads(lab.sql('SELECT doc FROM quality_releases WHERE id=?',(candidate['releaseId'],))[0][0])
                profile=private['profile']
                extra=next(n['id'] for n in private['graph']['nodes'] if n['config'].get('origin',{}).get('nodeId')=='extra')
                assert profile['nodes'][extra]['id']=='openai/gpt-6.2-sol' and profile['nodes'][extra]['fingerprint']
                assert profile['mcpPinned'][added['id']]['revision']==added['revision']
            built[kind]=candidate
        assert len(built)==9 and stable()==original
        for exposed in (real, lab.model.posts, lab.call('GET',f'/agents/{lab.agent}/releases'),
                        lab.sql('SELECT doc FROM quality_releases WHERE agent_id=?',(lab.agent,)),
                        lab.sql('SELECT doc FROM quality_decisions WHERE agent_id=?',(lab.agent,))):
            assert 'test-mcp-credential' not in json.dumps(exposed)
        assert not lab.sql('SELECT id FROM quality_experiments WHERE agent_id=?',(lab.agent,))
        assert len(tool.calls)==len(lab.model.writes)==1
        python=built['python']
        batch=lab.call('GET','/replays/'+python['batchIds'][0])
        side=lab.call('GET','/replays/'+batch['batchId']+'/cases/'+batch['cases'][0]['caseId'])
        for name,expected in [('baseline',17),('candidate',18)]:
            call=next(x for x in side[name]['decisions'] if x['type']=='function')
            assert call['reason']=='selected' and call['result']['value']==expected,call
        configure(lab,gates=[{'itemId':'refund','mode':'must'}])
        request=lab.call('POST',f'/agents/{lab.agent}/replays',dict(candidateId=python['candidateId'],
                         baselineReleaseId=lab.release,cases=[{'runId':real['request']['runId']}],selectedNodes=[]))
        manual=until(lab,'/replays/'+request['batchId'],{'completed'})
        gate=lab.call('GET','/gates/'+manual['gateId'])
        assert gate['decision']=='blocked' and not gate['changeCoverage'][0]['covered'],gate
        detail=lab.call('GET','/replays/'+manual['batchId']+'/cases/'+manual['cases'][0]['caseId'])
        call=next(x for x in detail['candidate']['decisions'] if x['type']=='function')
        assert call['resultSource']=='history' and call['result']['value']==17,call
        assert len(tool.calls)==len(lab.model.writes)==1
        print('US4 九类独立候选均成功构建，稳定发布物与线上曝光不变。Python 选中时重跑得到 18，同参未选复用 17，必过项阻断')
        return built,real
    finally:
        tool.close()


def run():
    with Lab() as lab:
        configure(lab, repairMode="confirm")
        req = create(lab, CHANGES[1])
        rid = req["repairId"]
        pending = until(lab, "/repairs/" + rid, {"awaiting_confirmation"})
        configure(lab, repairMode="auto")
        assert lab.call("GET", "/repairs/" + rid)["repairMode"] == "confirm"
        stale = dict(pending, proposalDigest="changed")
        decision(lab, stale, code=409)
        assert decision(lab, pending, False)["status"] == "rejected"
        decision(lab, pending, code=409)
        assert not lab.call("GET", "/repairs/" + rid).get("candidateId")
        assert len({row["objectKind"] for row in CHANGES}) == 9
        print("US4 mode, digest, rejection and candidate isolation passed")
        nine_kinds(lab)


if __name__ == "__main__":
    run()

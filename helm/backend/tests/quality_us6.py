"""009 离线准入。"""
from quality_support import Lab
from quality_us4 import CHANGES, configure, create, until


def qualified(lab):
    from quality_us2 import publish
    if not lab.call("GET", f"/agents/{lab.agent}/policy").get("activeVersion"):
        publish(lab, "refund")
    configure(lab, repairMode="auto", gates=[{"itemId": "refund", "mode": "observe"}])
    lab.model.answers["回归评测"] = {"scores": [{"itemId": "refund", "status": "pass", "reason": "测试回执"}]}
    existing = lab.call("GET", f"/requests?agentId={lab.agent}")["items"]
    turn = next((t for t in existing if t["status"] == "succeeded"), None)
    if turn is None:
        turn = lab.turn()
        lab.wait(turn["runId"])
    req = create(lab, CHANGES[1], cases=[{"runId": turn["runId"]}])
    repair = until(lab, "/repairs/" + req["repairId"], {"completed"})
    candidate = lab.call("GET", "/candidates/" + repair["candidateId"])
    batch = until(lab, "/replays/" + repair["batchIds"][0], {"completed"})
    gate = lab.call("GET", "/gates/" + batch["gateId"])
    assert gate["decision"] == "pass", gate
    return dict(candidateId=repair["candidateId"], gateId=gate["gateId"],
                reportDigest=gate["reportDigest"], releaseId=candidate["releaseId"],
                batchId=batch["batchId"], runId=turn["runId"], standardVersion=batch["targetStandardVersion"])


def gate_boundaries(lab, original):
    """只在临时库注入已评完的双侧样本，走实际批次收尾、报告生成和 Q31。"""
    import contextlib, json, sqlite3, time
    from quality_support import uid
    from quality_us4 import FIXTURES
    baseline=lab.sql('SELECT doc FROM quality_batches WHERE id=?',(original['batchId'],))[0][0]
    for fixture in json.loads((FIXTURES/'gates.json').read_text()):
        rule={'itemId':'refund','mode':'threshold','minPassBps':fixture['minPassBps'],
              'minCoverageBps':fixture['minCoverageBps']}
        configure(lab,gates=[rule])
        outcomes=['pass']*fixture['passed']+['fail']*fixture['failed']+['unknown']*fixture['unknown']
        batch=json.loads(baseline)
        batch_id=uid()
        batch.update(id=batch_id,batchId=batch_id,revision=1,automatic=False,status='queued',
                     acceptedCount=len(outcomes),completedCount=len(outcomes),cases=[])
        for key in ['summary','gateId','gateDecision']:
            batch.pop(key,None)
        batch['policy']['gates']=[rule]
        now=int(time.time()*1000)
        with contextlib.closing(sqlite3.connect(lab.rt.dir/'workflows.sqlite3')) as conn:
            for verdict in outcomes:
                case_id=uid()
                batch['cases'].append(dict(id=case_id,caseId=case_id,status='completed',
                                           originalRunId=original['runId'],trafficPurpose='acceptance'))
                for name in ('baseline','candidate'):
                    row=dict(id=uid(),agentId=lab.agent,parentId=batch_id,caseId=case_id,
                             side=name,status='completed',scores=[dict(itemId='refund',status=verdict)])
                    conn.execute('INSERT INTO quality_cases VALUES(?,?,?,?,?,?,?,?)',
                                 (row['id'],lab.agent,batch_id,'completed',1,now,now,json.dumps(row)))
            conn.execute('INSERT INTO quality_batches VALUES(?,?,?,?,?,?,?,?)',
                         (batch_id,lab.agent,batch['parentId'],'queued',1,now,now,json.dumps(batch)))
            conn.commit()
        view=until(lab,'/replays/'+batch_id,{'completed'})
        report=lab.call('GET','/gates/'+view['gateId'])
        assert report['decision']==fixture['expected'],report['checks']
        check=report['checks'][0]
        if fixture['passed']:
            assert check['passBps']==9444 and check['coverageBps']==9000,check
        else:
            assert check['passBps'] is None and check['coverageBps']==0,check
    print('US6 85/5/10 的通过率为 94.44%，覆盖率为 90%，未知样本不抬高通过率')


def shared_knowledge(lab):
    import json, time
    from agent_workspace import graph
    from quality_support import uid
    from quality_us2 import publish

    def api(method,path,body=None):
        status,data=lab.rt.api(method,path,body,uid())
        assert 200 <= status < 300,(method,path,status,data)
        return data
    library=api('POST','/knowledge-bases',{'name':'共用时效','tags':['售后']})
    lib=library['id']
    kb='/knowledge-bases/'+lib
    api('POST',kb+'/faqs',{'revision':library['revision'],'question':'退款','answer':'7 天到账','tags':['退款']})
    old=api('GET',kb)['chunks'][0]
    flows=[]
    for intent in ('refund','order'):
        flow=graph('退款处理 '+intent, '{{text}}')
        flow['nodes'].append({'id':'kb','type':'knowledge','x':100,'y':120,
                              'config':{'libraryId':lib,'query':'{{question}}','topK':'3','contentTags':['退款']}})
        flow['edges']=[{'id':a+'_'+b,'from':a,'to':b,'port':'next'} for a,b in [('in','kb'),('kb','out')]]
        saved=api('POST','/workflows',{'graph':flow})
        flows.append({'workflowId':saved['id'],'intent':intent,'priority':10+len(flows),'description':'退款查询 '+intent})

    def agent(config):
        lab.agent=lab.new_agent(config)
        lab.release=lab.register(lab.agent)
        publish(lab)
        configure(lab,repairMode='auto',gates=[{'itemId':'refund','mode':'observe'}])
        return lab.agent,lab.release
    direct={'libraries':[lib],'contentTags':['退款']}
    second,_=agent(direct)
    first,stable=agent({'flows':flows})
    lab.model.intent='refund'
    def query(agent_id):
        detail=lab.wait(lab.turn('退款',agentId=agent_id)['runId'])
        assert detail['request']['status']=='succeeded', detail['request']
        return json.dumps([x['result']['hits'] for x in detail['calls'] if x['targetId']==lib],ensure_ascii=False)
    assert '7 天到账' in query(first)
    # 两条引用必须有各自真实走过的样本，不能仅靠 refund 路径证明 order 也有覆盖。
    lab.model.intent='order'
    assert '7 天到账' in query(first)
    lab.model.intent='refund'
    old_report=qualified(lab)
    status,error=lab.rt.api('PUT',kb+'/chunks/'+old['id'],dict(revision=old['revision'],question='退款',answer='高危改写',active=True))
    assert status==409 and error.get('error',error)['code']=='KNOWLEDGE_REVIEW_REQUIRED', (status,error)

    def proposed():
        req=create(lab,{'objectKind':'knowledge','resourceId':lib,'chunkId':old['id'],
                         'sourceRevision':old['revision'],'fieldPath':'content',
                         'after':{'question':'退款','answer':'3 天到账','active':True,'tags':['退款','售后']}})
        row=until(lab,'/repairs/'+req['repairId'],{'completed'})
        url='/knowledge-changes/'+row['knowledgeChangeId']
        deadline=time.monotonic()+35
        while time.monotonic()<deadline:
            change=lab.call('GET',url+'/impact')
            if len(change['batchIds'])==len(change['references']):
                break
            time.sleep(.1)
        assert len(change['batchIds'])==len(change['references']),change['results']
        assert all(r['status']=='pass' and r['previewCovered'] for r in change['results']),change['results']
        for result in change['results']:
            if result['agentId']==first:
                assert len(result['pathCoverage'])==2 and all(x['covered'] for x in result['pathCoverage'])
            for side,text in [('baseline','7 天到账'),('candidate','3 天到账')]:
                hits=[p['hits'] for p in result['previews'] if p['side']==side]
                assert text in json.dumps(hits,ensure_ascii=False),hits
        assert api('GET',kb)['chunks'][0]['answer']=='7 天到账'
        body={k:change[k] for k in ('batchIds','impactId','impactDigest')}
        body.update(expectedRevision=change['revision'],reason='核对所有引用方')
        return url,change,body
    url,change,body=proposed()
    refs={r['agentId']:r for r in change['references']}
    assert set(refs)=={first,second} and len(refs[first]['paths'])==2
    assert all(not p['direct'] for p in refs[first]['paths'])
    assert refs[second]['paths'][0]['direct'] and any(x['agentId']==second for x in change['missingEvidence'])
    one=lab.call('GET',url+'/impact?agentId='+first)
    lab.call('POST',url+'/publish',dict(body,batchIds=one['batchIds']),409)
    lab.call('POST',url+'/publish',dict(body,impactDigest='changed'),409)
    only_example=next(s for s in change['affectedCases'] if s['agentId']==first and s.get('sampleRef'))
    partial=lab.call('POST',f'/agents/{first}/replays',dict(candidateId=change['candidateId'],
                         baselineReleaseId=stable,impactId=change['impactId'],cases=[only_example]))
    until(lab,'/replays/'+partial['batchId'],{'completed'})
    narrower=lab.call('GET',url+'/impact')
    assert not narrower['canPublish'] and any(r.get('missingCases') for r in narrower['results'])
    lab.call('POST',url+'/publish',dict(body,batchIds=narrower['batchIds']),409)
    third,_=agent(direct)
    lab.agent,lab.release=first,stable
    assert lab.call('GET',url+'/impact')['stale']
    lab.call('POST',url+'/publish',body,409)
    url,change,body=proposed()
    receipt=lab.call('POST',url+'/publish',body)
    assert {x['agentId'] for x in receipt['affectedAgents']}=={first,second,third}
    assert lab.call('GET','/gates/'+old_report['gateId'])['stale']
    assert api('GET',kb)['chunks'][0]['answer']=='3 天到账'
    assert all('3 天到账' in query(a) for a in [first,second,third])
    from quality_us7 import approve, effect, upstream
    from quality_us4 import FIXTURES
    from runtime_support import await_value
    exp_url=f'/agents/{first}/experiments'
    def experiment(report, expected=None):
        traffic=json.loads((FIXTURES/'traffic.json').read_text())
        return lab.call('POST',exp_url,dict(traffic, candidateId=report['candidateId'],gateId=report['gateId'],
                             baselineReleaseId=stable,routingMode='upstream'),expected)
    experiment(old_report,409)
    current=qualified(lab)
    exp=experiment(current)['experimentId']
    approval=approve(lab,exp)
    effect(lab,exp,approval,1)
    configure(lab,repairMode='confirm',riskRules=[{'itemId':'refund','evidenceType':'rule',
             'condition':{'keyword':'已重复退款'},'action':'rollback'}])
    session=uid()
    b=lab.turn('已重复退款',session=session,**upstream(exp,'B'))
    assert b['releaseId']==current['releaseId']
    lab.wait(b['runId'])
    await_value(lambda:lab.call('GET','/experiments/'+exp),lambda r:r['status']=='rolled_back')
    a=lab.turn('退款',session=session,**upstream(exp,'B'))
    assert a['releaseId']==stable
    after=lab.wait(a['runId'])
    assert any('3 天到账' in json.dumps(c['result']['hits'],ensure_ascii=False) for c in after['calls'] if c['targetId']==lib)
    assert '3 天到账' in query(second)
    print('US6 双子流程与直接绑定去重、无历史补例、引用新增阻断及三方同步发布通过。单 Agent 回滚后仍查到新内容')


def table_attribution(lab):
    import base64
    from quality_us2 import end, publish
    from quality_support import uid
    from runtime_support import await_value
    status,library=lab.rt.api('POST','/knowledge-bases',{'name':'供应商时限表','tags':['售后']})
    assert status==201
    lib=library['id']
    kb='/knowledge-bases/'+lib
    record='检索词,时限,业务\n退款,7 天到账,售后\n'
    status,result=lab.rt.api('POST',kb+'/import',dict(revision=library['revision'],filename='rules.csv',
        data=base64.b64encode(record.encode()).decode(),mapping={'search':['检索词'],'display':['时限'],'metadata':['业务']},
        tags=['退款']))
    assert status==200,result
    old=lab.rt.api('GET',kb)[1]['chunks'][0]
    lab.agent=lab.new_agent({'libraries':[lib],'contentTags':['退款']})
    lab.release=lab.register(lab.agent)
    publish(lab)
    configure(lab,repairMode='auto',inspection={'idleSec':900,'sampleBps':10000},gates=[{'itemId':'refund','mode':'must'}])
    turn=lab.turn('退款')
    real=lab.wait(turn['runId'])
    k=next(c for c in real['calls'] if c['type']=='knowledge')
    assert k['result']['hits'][0]['id']==old['id']
    lab.model.answers['会话深检']={'findings':[dict(runId=turn['runId'],itemId='refund',status='fail',
         nodeId=k['nodeId'],reason='已改为 3 天，表格内容仍是 7 天',evidence=[{'callId':k['callId']}])]}
    lab.model.answers['工作流归因']=dict(rootCause=dict(nodeId=k['nodeId'],fieldPath='content',summary='检索时效过期'),
        changes=[dict(objectKind='knowledge',nodeId=k['nodeId'],resourceId=lib,chunkId=old['id'],fieldPath='content',
                      after={'text':'3 天到账','tags':['仓储']})])
    lab.model.answers['回归评测']={'scores':[dict(itemId='refund',status='pass',reason='已排除不适用的结果')]}
    lab.call('POST',end(lab,turn),{'eventId':uid(),'lastTurnId':turn['turnId']},source=True)
    task=await_value(lambda:lab.call('GET','/repairs?agentId='+lab.agent)['items'],bool,timeout=12)[0]
    repair=until(lab,'/repairs/'+task['repairId'],{'completed'})
    assert repair['rootCause']['runId']==turn['runId'] and not repair.get('approval')
    patch=repair['proposal']['changes'][0]
    assert patch['sourceRevision']==old['revision'] and patch['after']['tags']==['仓储']
    url='/knowledge-changes/'+repair['knowledgeChangeId']
    impact=lab.call('GET',url+'/impact')
    assert impact['canPublish'],impact['results']
    effects=impact['results'][0]['previews']
    assert any(x['hits'] for x in effects if x['side']=='baseline')
    assert all(not x['hits'] for x in effects if x['side']=='candidate')
    assert lab.rt.api('GET',kb)[1]['chunks'][0]['tags']==['退款']
    receipt=lab.call('POST',url+'/publish',dict(expectedRevision=impact['revision'],impactId=impact['impactId'],
           impactDigest=impact['impactDigest'],batchIds=impact['batchIds'],reason='按时效调整适用的内容标签'))
    assert receipt['changedItems']==[old['id']]
    new=lab.rt.api('GET',kb)[1]['chunks'][0]
    assert new['text']=='3 天到账' and new['tags']==['仓储']
    assert new['original']==old['original'] and new['metadata']==old['metadata'] and new['mapping']==old['mapping']
    print('US6 自动归因到真实命中表格切片，候选按标签排除，确认后更新并保留原始行和映射')


def run():
    with Lab() as lab:
        item = qualified(lab)
        assert item["releaseId"] != lab.release
        assert item["reportDigest"]
        print("US6 candidate, batch and offline admission passed")
        gate_boundaries(lab,item)
        shared_knowledge(lab)
        table_attribution(lab)


if __name__ == "__main__":
    run()

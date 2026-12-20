"""009 双侧回放。"""
from tests.support.quality.quality_support import Lab
from tests.support.quality.repairs import until
from tests.support.quality.business import boot_business


def write_isolation(lab):
    import json
    from tests.support.authoring_fixture import AuthoringFixture
    from tests.support.quality.repairs import create, CHANGES
    from tests.support.quality.standards import policy as configure
    from tests.support.quality.standards import publish
    tool=AuthoringFixture()
    try:
        write,read,sandbox,server,saved=boot_business(lab,tool)
        publish(lab)
        configure(lab,repairMode='auto',gates=[{'itemId':'refund','mode':'observe'}],
                  replayTargets=[{'resourceId':read,'revision':1,'access':'read','sandboxId':sandbox,'sandboxRevision':1}])
        lab.model.answers['回归评测']={'scores':[{'itemId':'refund','status':'pass','reason':'模拟发券',
                                             'requiresOutcome':True}]}
        def simulate(request):
            command=json.loads(request['messages'][-1]['content'])
            if command['kind']=='api':
                return {'status':200,'response':{'status':'credited','count':1}}
            return {'content':[{'type':'text','text':'模拟调用'}],'isError':False}
        lab.model.answers['模拟工具']=simulate
        turn=lab.turn()
        d=lab.wait(turn['runId'])
        assert d['request']['status']=='succeeded', d['request']
        assert len(tool.calls)==1 and len(lab.model.writes)==1
        nodes={c['targetId']:c['nodeId'] for c in d['calls']}
        before=(len(tool.calls),len(lab.model.writes))
        patch=create(lab,CHANGES[1],cases=[{'runId':turn['runId']}])
        task=until(lab,'/repairs/'+patch['repairId'],{'completed'})
        def run_case(variables, error=None):
            batch=lab.call('POST',f'/agents/{lab.agent}/replays',
                           dict(candidateId=task['candidateId'],baselineReleaseId=lab.release,
                                cases=[{'runId':turn['runId']}],
                                selectedNodes=[{'nodePath':[x]} for x in variables]))
            url='/replays/'+batch['batchId']
            view=until(lab,url,{'completed'})
            detail=lab.call('GET',url+'/cases/'+view['cases'][0]['caseId'])
            assert before==(len(tool.calls),len(lab.model.writes)), '回放意外提交了真实写入'
            for side in ('baseline','candidate'):
                if error:
                    assert detail[side].get('error',{}).get('code')==error,detail[side].get('error')
                else:
                    assert not detail[side].get('error'),detail[side].get('error')
            return detail
        detail=run_case([nodes[write],'answer'])
        for side in ('baseline','candidate'):
            calls=detail[side]['decisions']
            assert [x['resultSource'] for x in calls if x['targetId']==write]==['simulated']
            assert [x['resultSource'] for x in calls if x['type']=='mcp']==['simulated']
            assert [x['round'] for x in calls if x['nodeId']=='answer' and x['type']=='llm']==[1,2]
            original=next(x for x in calls if x['targetId']==read)
            assert original['resultSource']=='history' and original['result']['response']['count']==0
            assert detail[side]['scores'][0]['status']=='unknown'
        selected=run_case([nodes[read]])
        for side in ('baseline','candidate'):
            assert next(x for x in selected[side]['decisions'] if x['targetId']==read)['resultSource']=='sandbox'
        changed=selected['candidate']['decisions']
        assert any(x['nodeId']=='answer' and x['type']=='llm' and x['reason']=='changed' for x in changed)
        assert any(x['type']=='mcp' and x['resultSource']=='history' for x in changed)
        lab.model.answers['模拟工具']={'status':200,'response':{'status':17}}
        run_case([nodes[write]],'SIMULATION_INVALID')
        lab.model.answers['模拟工具']={'content':[{'type':'text','text':{}}]}
        run_case(['answer'],'SIMULATION_INVALID')
        print('US5 真实隔离回环 API 与 MCP 原始写调用各 1 次，回放新增均为 0，模拟后查券复用 0 张，非法模拟返回均被阻断')
    finally:
        tool.close()


def interruption(lab, values):
    """在基线评分入口暂停，检查取消和进程退出后是否重复派发。"""
    import threading
    import time
    regular=lab.model.answers['回归评测']
    def interrupt():
        reached=threading.Event()
        resume=threading.Event()
        def wait_for_test(request):
            reached.set()
            resume.wait(timeout=12)
            return regular
        lab.model.answers['回归评测']=wait_for_test
        req=lab.call('POST',f'/agents/{lab.agent}/replays',values)
        url='/replays/'+req['batchId']
        assert reached.wait(8),'未等待到基线评测入口'
        view=lab.call('GET',url)
        assert view['status']=='running'
        case=url+'/cases/'+view['cases'][0]['caseId']
        saved=lab.call('GET',case)['baseline']['decisions']
        assert saved and saved[-1]['resultSource']=='executed'
        return url,view,case,saved,resume
    url,view,case,saved,resume=interrupt()
    before=len(lab.model.posts)
    try:
        out=lab.call('POST',url+'/cancel',{'expectedRevision':view['revision'],'reason':'隔离测试主动停止'})
        assert out['status']=='cancelled' and not out.get('gateId')
    finally:
        resume.set()
    time.sleep(.15)
    after=lab.call('GET',case)
    assert not after['candidate']['decisions'] and len(lab.model.posts)==before
    assert after['baseline']['decisions']==saved
    url,view,case,saved,resume=interrupt()
    lab.rt.end(crash=True)
    lab.model.answers['回归评测']=regular
    resume.set()
    lab.rt.start()
    finished=until(lab,url,{'completed'})
    restored=lab.call('GET',case)
    assert restored['baseline']['decisions']==saved
    assert len([x for x in restored['candidate']['decisions'] if x['nodeId']=='answer'])==1
    assert len(lab.sql('SELECT id FROM quality_gates WHERE parent_id=?',(view['batchId'],)))==1
    assert finished['completedCount']==1 and finished['targetStandardVersion']==values['targetStandardVersion']
    print('US5 批次取消后无新派发，重启后沿用已完成的基线调用并且只产生一份报告')


def run():
    from tests.support.quality.admission import qualified
    with Lab() as lab:
        result = qualified(lab)
        run_id = result["runId"]
        values = dict(candidateId=result["candidateId"], baselineReleaseId=lab.release,
                      targetStandardVersion=result["standardVersion"], cases=[{"runId": run_id}],
                      selectedNodes=[{"nodePath": ["answer"]}])
        batch = lab.call("POST", f"/agents/{lab.agent}/replays", values)
        base = "/replays/" + batch["batchId"]
        view = until(lab, base, {"completed"})
        case = lab.call("GET", base + "/cases/" + view["cases"][0]["caseId"])
        for side in ("baseline", "candidate"):
            ds = case[side]["decisions"]
            assert any(t["reason"] == "selected" and t["resultSource"] != "history" for t in ds), ds
            assert any(t["reason"] == "matched" and t["resultSource"] == "history" for t in ds), ds
        assert case["originalRunId"] == run_id
        print("US5 matched/selected passed on baseline and candidate")
        interruption(lab,values)
        write_isolation(lab)


if __name__ == "__main__":
    run()

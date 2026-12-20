"""稳定版本与历史取证，包含草稿更新和跨运行清理。"""
import json,hashlib
from urllib.parse import urlencode
from tests.support.identity import stamp, uid
from tests.support.quality.quality_support import Lab
from tests.support.runtime_support import await_value

def tools_and_parallel(lab):
    from tests.support.authoring_fixture import AuthoringFixture
    from tests.support.quality.refund import provision
    tool=AuthoringFixture()
    try:
        api,_,flow=provision(lab)
        code,server=lab.rt.api("POST","/mcp/servers",{"name":"回执工具","endpoint":tool.url+"/mcp",
            "token":"test-mcp-credential","tools":[tool.echo]})
        assert code==200,server
        config=lab.rt.api("GET","/agents/"+lab.agent)[1]["config"]
        config["tools"]=[server["id"]+"/echo"]
        lib=lab.rt.api("POST","/knowledge-bases",{"name":"第二个库","tags":["售后"]})[1]
        lab.rt.api("POST","/knowledge-bases/"+lib["id"]+"/faqs",dict(revision=lib["revision"],question="退款",answer="需以回执为准",tags=["退款"]))
        config["libraries"].append(lib["id"])
        lab.agent=lab.new_agent({**config,"name":"工具重试与多库查询"})
        lab.release=lab.register(lab.agent)
        edit={"name":"回执工具","endpoint":tool.url+"/mcp","revision":server["revision"],
              "tools":[dict(tool.echo,description="已变化的工具说明")]}
        code,updated=lab.rt.api("PUT","/mcp/servers/"+server["id"],edit)
        assert code==200,updated
        lab.model.tool=2
        tool.behavior="retry-initialize"
        turn=lab.turn("请查退款")
        d=lab.wait(turn["runId"])
        assert d["request"]["status"]=="succeeded",d["request"]
        assert len({c["targetId"] for c in d["calls"] if c["type"]=="knowledge"})==2
        calls = [c for c in d["calls"] if c["type"] == "mcp"]
        # 首次握手失败可重试。两个业务调用各派发一次，失败时只打印诊断字段。
        attempts = [(c["attempt"], c["status"], (c.get("error") or {}).get("code")) for c in calls]
        assert [c["attempt"] for c in calls] == [1, 2, 1], (attempts, tool.methods)
        assert [c["selectedAttempt"] for c in calls] == [False, True, True]
        assert len({c["callId"] for c in calls}) == 2 and len(tool.calls) == 2
        assert tool.methods.count("initialize") == 3, tool.methods
        assert tool.methods.count("notifications/initialized") == 2, tool.methods
        assert calls[0]["result"]["delivery"] == "notSent"
        assert calls[0]["providerCallId"] == calls[1]["providerCallId"] != calls[2]["providerCallId"]
        rounds=[c for c in d["calls"] if c["nodeId"]=="answer" and c["type"]=="llm"]
        assert [c["round"] for c in rounds]==[1,2]
        assert rounds[0]["input"]["tools"][0]["function"]["description"]==tool.echo["description"]
        assert len(d["edges"])>=6
        return {"libraries":2,"mcpAttempts":len(calls),"mcpSent":len(tool.calls),"answerRounds":len(rounds)}
    finally:tool.close()

def run():
    with Lab() as lab:
        a=lab.agent
        base='/agents/'+a
        count=len(lab.model.posts)
        first=lab.turn(session=uid(),userId='U17')
        detail=lab.wait(first['runId'])
        assert detail['request']['status']=='succeeded',str(detail)[:320]
        assert detail['request']['releaseId']==lab.release and detail['graph']['nodes']
        assert any(x['type']=='llm' and x['inputMd5'] and x['selectedAttempt'] for x in detail['calls'])
        assert len(lab.model.posts)>count
        assert 'userId' not in detail['request']
        path='/requests/'+first['runId']
        filtered=lab.call("GET",path+"?callId="+detail["calls"][0]["callId"])
        assert filtered["calls"]==detail["calls"][:1]
        cursor=None
        fetched=[]
        for _ in range(24):
            query={"limit":2}
            if cursor:query["cursor"]=cursor
            sl=lab.call("GET",path+"?"+urlencode(query))
            fetched.extend(x["id"] for x in sl["steps"]+sl["calls"])
            cursor=sl.get("nextCursor")
            if not cursor:break
        assert fetched==[x["id"] for x in detail["steps"]+detail["calls"]]
        assert len(set(fetched))==len(fetched)
        for call in detail['calls']:
            canon=json.dumps(call["input"],sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
            assert hashlib.md5(canon).hexdigest()==call['inputMd5']
        lab.call("POST",base+"/releases",{"reason":"不能覆盖已有基线"},409)
        saved=lab.rt.api('GET',base)[1]
        config=saved['config']
        config['persona']='更新后仅用于调试'
        code,changed=lab.rt.api('PUT',base,{'revision':saved['revision'],'config':config})
        assert code==200,(code,changed)
        frozen=lab.wait(lab.turn('再问退款')['runId'])
        assert frozen['request']['releaseId']==lab.release
        assert '更新后仅用于调试' not in json.dumps(frozen['graph'],ensure_ascii=False)
        sid=uid()
        assert lab.rt.api('POST',base+'/sessions',{'id':sid})[0]==201
        debug=lab.rt.api('POST',base+'/sessions/'+sid+'/turns',{'id':uid(),'message':'调试'})[1]
        probe=lab.rt.wait(debug['runId'])
        assert '更新后仅用于调试' in json.dumps(probe['graph'],ensure_ascii=False)
        assert len(lab.call('GET','/requests?agentId='+a+'&trafficSource=online')['items'])==2
        for item,source in [(first,"online"),(debug,"debug")]:
            status,oldlog=lab.rt.api('GET','/request-logs/'+item['runId'])
            assert status==200 and oldlog["request"]["agentId"]==a
            assert oldlog["request"]["trafficSource"]==source
        status,_=lab.rt.api('GET','/request-logs/'+first['runId'])
        assert status==200
        lab.edit('update runs set terminal_ms=1 where id=?',(first['runId'],))
        lab.rt.end();lab.rt.start()
        assert lab.rt.api('GET','/runs/'+first['runId'])[0]==404
        kept=lab.call('GET','/requests/'+first['runId'])
        assert kept['graph']==detail['graph'] and kept["request"]["contentExpired"]
        assert [x['callId'] for x in kept['calls']]==[x['callId'] for x in detail['calls']]
        assert all(not x["reusable"] and "input" not in x and "result" not in x for x in kept["calls"])
        assert kept["request"]["archived"] and kept["request"]["currentWorkflowRevision"]>kept["request"]["workflowRevision"]
        return {'stable':True,'calls':len(kept['calls']),'archived':True,**tools_and_parallel(lab)}
if __name__=='__main__':print(run())

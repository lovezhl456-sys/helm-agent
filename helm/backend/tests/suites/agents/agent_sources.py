"""来源升级与主图保护，使用独立服务和模型替身。"""
import json

from tests.support.runtime_support import model_graph
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.agent_workspace import graph
from tests.support.workflow import check_api


def recover_missing_policy(lab, api):
    # 在临时库中还原旧版本的生成基线。来源没有升版，主画布另有用户的布局编辑。
    graph = model_graph("qwen", "test")["graph"]
    strict = {"toolCallMode": "strict", "backupModelId": "deepseek/deepseek-flash"}
    graph["nodes"][1]["config"].update(strict)
    source = api("POST", "/workflows", {"graph": graph}, 201, uid())
    path = "/agents/" + lab.new_agent({"flows": [{"workflowId": source["id"]}]})
    agent = api("GET", path)
    assert not agent["sources"][0].get("policyUpdateAvailable")
    workflow = agent["workflowId"]
    canvas = "/workflows/" + workflow

    def model(g):
        return next(n for n in g["nodes"] if n["config"].get("origin", {}).get("nodeId") == "p")

    legacy = api("GET", canvas)["graph"]
    for field, value in strict.items():
        assert model(legacy)["config"].pop(field) == value
    lab.edit("UPDATE agent_graph_bases SET graph_json=? WHERE workflow_id=?", (json.dumps(legacy), workflow))
    model(legacy)["x"] += 17
    api("PUT", canvas, {"revision": agent["workflowRevision"], "graph": legacy})
    old = api("GET", path)
    assert old["sources"][0]["policyUpdateAvailable"] is True
    request = {"revision": old["revision"], "config": old["config"],
               "adoptSources": {source["id"]: source["revision"]}}
    preview = api("POST", path + "/preview", request)
    assert preview["changes"]
    api("PUT", path, request, 409)
    assert "backupModelId" not in model(api("GET", canvas)["graph"])["config"]
    updated = api("PUT", path, dict(request, previewKey=preview["previewKey"]))
    assert not updated["sources"][0].get("policyUpdateAvailable")
    assert updated["sources"][0]["revision"] == source["revision"]
    model(legacy)["config"].update(strict)
    assert api("GET", canvas)["graph"] == legacy
    print("旧版同修订号经预览补回模型设置，主画布编辑保留")

def run():
    with Lab(seed=False) as lab:
        api=lambda *args:check_api(lab,*args)
        flow=api('POST','/workflows',{'graph':graph('查单','旧答复')},201,uid())
        general=api('GET','/workflows?kind=general')['items'][0]
        agent=lab.new_agent({'name':'版本验收','persona':'按事实答复','preprocessors':[general['id']],
                             'flows':[{'workflowId':flow['id']}]})
        path='/agents/'+agent
        a=api('GET',path)
        w='/workflows/'+a['workflowId']
        def result():
            return next(n['config']['template'] for n in api('GET',w)['graph']['nodes'] if n['type']=='flowOutput' and n['config']['origin']['workflowId']==flow['id'])
        g=flow['graph']
        next(n for n in g['nodes'] if n['type']=='end')['config']['template']='新答复'
        api('PUT','/workflows/'+flow['id'],{'revision':1,'graph':g})
        api('PATCH','/workflows/'+general['id'],{'revision':1,'name':'升级前置'})
        def request(a,**extra):
            return {'revision':a['revision'],'config':a['config'],**extra}
        assert api('PUT',path,request(a))['revision']==a['revision']
        a=api('PUT',path,request(a,config=dict(a['config'],opening='欢迎')))
        assert result()=='旧答复'
        assert {s['revision'] for s in a['sources']}=={1}
        req=request(a,adoptSources={flow['id']:2})
        before=api('POST',path+'/preview',req)
        assert result()=='旧答复'
        api('PUT',path,req,409)
        head=api('GET',w)
        head['graph']['nodes'][0]['x']+=8
        api('PUT',w,{'revision':head['revision'],'graph':head['graph']})
        api('PUT',path,dict(req,previewKey=before['previewKey']),409)
        assert result()=='旧答复'
        def apply(req):
            preview=api('POST',path+'/preview',req)
            return api('PUT',path,dict(req,previewKey=preview['previewKey']))
        a=apply(req)
        assert result()=='新答复'
        assert {s['id']:s['revision'] for s in a['sources']}=={flow['id']:2,general['id']:1}
        a=apply(request(a,adoptSources={general['id']:2}))
        assert {s['revision'] for s in a['sources']}=={2}
        print('来源冻结、显式升级、预览防冲突与独立前置通过')
        recover_missing_policy(lab, api)
if __name__=='__main__':
    run()

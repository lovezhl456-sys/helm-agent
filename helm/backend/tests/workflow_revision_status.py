"""013 隔离验证。运行一次，再改名，历史成功不能属于新修订。"""
from quality_support import Lab, uid
from agent_workspace import graph
from agent_preprocessors import check_api
from urllib.parse import urlencode
from runtime_support import human_graph, await_value
import json


def version_fixture(lab, complete=True):
    """V 样例。所有修订都由受支持的保存接口产生，只有旧数据缺字段才修改隔离库。"""
    rt=lab.rt
    def call(*args):
        return check_api(lab,*args)
    target=call("POST","/workflows",{"graph":graph("准备修订","旧版")},201,uid())
    path="/workflows/"+target["id"]
    def commit(title):
        return call("PATCH",path,{"revision":target["revision"],"name":title})
    for n in range(2,28):
        target=commit("准备修订 "+str(n))
    target=commit("答复人工审核")
    assert target["revision"]==28
    def run():
        return rt.create(dict(workflowId=target["id"],workflowRevision=target["revision"],graph=target["graph"],input="验证公告"))
    history=run()
    assert rt.wait(history)["run"]["status"]=="succeeded"
    frozen=rt.snap(history)
    for n in range(29,43):
        target=commit("新一版 "+str(n))
    edited=human_graph()["graph"]
    edited["name"]="公告字数检查"
    edited["edges"][0]["breakpoint"]={"mode":"always"}
    target=call("PUT",path,dict(revision=42,graph=edited))
    assert target["revision"]==43
    def card():
        args=urlencode({"q":target["name"],"kind":"business","type":"ordinary","cards":"true"})
        rows=call("GET","/catalog/workflows/items?"+args)["items"]
        return next(i for i in rows if i["id"]==target["id"])
    before=card()
    assert before["lastRunStatus"] is None and before["latestRun"]["runId"]==history
    assert before["latestRun"]["workflowRevision"]==28
    old=rt.snap(history)
    assert old==frozen
    assert old["graph"]["name"]=="答复人工审核" and old["run"]["workflowRevision"]==28
    assert "currentWorkflow" not in old
    trace=call("GET","/request-logs/"+history)["request"]
    assert trace["currentWorkflow"]=={"name":target["name"],"revision":43},trace.get("currentWorkflow")
    result=dict(workflowId=target["id"],history=history,revision=43,old=28)
    if not complete:
        return result
    def approve(rid,choice):
        bp=await_value(lambda:rt.snap(rid),lambda x:x["pendingBreakpoint"])["pendingBreakpoint"]
        call("POST",f"/runs/{rid}/breakpoints/{bp['edgeId']}/release",{})
        pending=rt.wait(rid,{"waiting_approval"})["pendingApproval"]
        assert rt.decide(rid,pending["approvalId"],choice)[0]==200
        return rt.wait(rid)["run"]["status"]
    older=run()
    await_value(lambda:rt.snap(older),lambda x:x["pendingBreakpoint"])
    assert card()["lastRunStatus"]=="running"
    failure=run()
    assert approve(failure,"reject")=="failed"
    assert card()["lastRunStatus"]=="failed"
    success=run()
    assert approve(success,"approve")=="succeeded"
    assert approve(older,"approve")=="succeeded"
    assert card()["currentRun"]["runId"]==success
    unknown=run()
    assert approve(unknown,"approve")=="succeeded"
    lab.edit("UPDATE runs SET workflow_revision=NULL WHERE id=?",(unknown,))
    current=card()
    assert current["currentRun"]["runId"]==success and current["latestRun"]["workflowRevision"] is None
    assert call("GET","/request-logs/"+unknown)["request"]["workflowRevision"] is None
    call("DELETE",path,dict(revision=43))
    assert not rt.snap(history)["workflowAvailable"]
    deleted=call("GET","/request-logs/"+history)["request"]
    assert deleted["workflowDeleted"] and "currentWorkflow" not in deleted
    rt.end()
    lab.edit("UPDATE runs SET terminal_ms=terminal_ms-8*86400000 WHERE id=?",(history,))
    rt.start()
    assert call("GET","/runs/"+history,None,404)["error"]["code"]=="RUN_NOT_FOUND"
    assert call("GET","/request-logs/"+history,None,404)["error"]["code"]=="RUN_NOT_FOUND"
    result.update(current=success,late=older,failed=failure,unknown=unknown,deleted=True,expired=True)
    return result

def main():
    with Lab(seed=False) as lab:
        def api(*args):
            return check_api(lab, *args)

        source = api("POST", "/workflows", {"graph":graph("回执来源","原版")},201,uid())
        target = source["id"]
        def listed(**fields):
            return api("GET","/workflows?"+urlencode(fields))["items"]
        def card():
            return next(x for x in listed() if x["id"] == target)
        def run(w):
            r = lab.rt.create(dict(workflowId=target,workflowRevision=w["revision"],graph=w["graph"],input="样例查询"))
            assert lab.rt.wait(r)["run"]["status"]=="succeeded"
            return r

        first = run(source)
        renamed = api("PATCH","/workflows/"+target,{"revision":1,"name":"只改名称"})
        item = card()
        assert item["revision"]==2 and item["lastRunStatus"] is None, item
        assert item["latestRun"]["workflowRevision"]==1 and item["latestRun"]["runId"]==first
        second = run(renamed)
        assert card()["currentRun"]["runId"]==second and card()["lastRunStatus"]=="succeeded"
        assert listed(q=target.upper())[0]["id"]==target
        a=lab.new_agent({"name":"保护测试","persona":"依据回执答复","flows":[{"workflowId":target}]})
        owner=api("GET","/agents/"+a)["workflowId"]
        assert target in {e["id"] for e in listed(type="ordinary")}
        assert {owner,api("POST","/agents/template",{})["id"]} == {e["id"] for e in listed(type="agent")}
        assert not listed(kind="general",type="agent")
        api("GET","/workflows?type=xxx",None,400)
        api("DELETE","/workflows/"+target,{"revision":2},409)
        assert api("GET","/workflows/"+target)["revision"]==2
        history=api("GET","/request-logs?source=debug&workflowRevision=1&workflowId="+target)["items"]
        assert len(history)==1 and history[0]["runId"]==first
        assert not api("GET","/request-logs?source=online")["items"]
        api("GET","/request-logs?source=invalid",None,400)
        print(json.dumps(version_fixture(lab)))
        print("本版和历史运行、类型交集、删除保护、请求来源及修订筛选通过。")


if __name__=="__main__":
    main()

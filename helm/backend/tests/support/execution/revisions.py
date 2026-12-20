"""构造同一工作流多份修订与历史运行。"""
from tests.support.identity import uid
from tests.support.agent_workspace import graph
from tests.support.workflow import check_api
from urllib.parse import urlencode
from tests.support.runtime_support import human_graph, await_value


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

"""013 隔离验证。运行一次，再改名，历史成功不能属于新修订。"""
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.agent_workspace import graph
from tests.support.workflow import check_api
from urllib.parse import urlencode
import json
from tests.support.execution.revisions import version_fixture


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

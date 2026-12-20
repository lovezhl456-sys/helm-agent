"""只授权 Agent 主图的观察员不得经请求、会话、流式事件及回归详情读取受限库。"""
from urllib.parse import urlencode
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.team import Member, enable


def run():
    with Lab(seed=False) as lab:
        rt=lab.rt
        status, row=rt.api("POST","/knowledge-bases",{"name":"内部售后知识"})
        assert status==201
        library=row["id"]
        sentinel="内部凭据核验-"+uid()
        status,_=rt.api("POST",f"/knowledge-bases/{library}/faqs",dict(revision=1,question="退款",answer=sentinel))
        assert status==201
        lab.agent=lab.new_agent(dict(libraries=[library]))
        lab.release=lab.register(lab.agent)
        req=lab.turn("退款")
        run=lab.wait(req["runId"])
        assert run["request"]["status"]=="succeeded"
        assert any(c.get("type")=="knowledge" and sentinel in str(c) for c in run["calls"])
        agent=lab.agent
        path=f"/agents/{agent}/sessions"
        sid=uid()
        assert rt.api("POST",path,dict(id=sid))[0]==201
        session=path+"/"+sid
        debug=rt.api("POST",session+"/turns",dict(id=uid(),message="退款"))[1]["runId"]
        assert rt.wait(debug)["run"]["status"]=="succeeded"
        owner=Member(rt,enable(rt))
        def grant(name,kinds):
            record=owner.call("POST","/team/members",dict(name=name,active=True,actions=["view","debug"],
                             resources={"agents":[agent],**kinds}),201)
            return Member(rt,record["accessKey"])
        restricted=grant("仅主图",{})
        cleared=grant("获准查库",{"knowledge":[library]})
        run=req["runId"]
        for run_id in (run,debug):
            for endpoint in ("/runs/"+run_id, "/runs/"+run_id+"/nodes/start", "/request-logs/"+run_id,
                             "/runs/"+run_id+"/timeline", "/runs/"+run_id+"/events"):
                body=restricted.call("GET",endpoint,status=403)
                assert sentinel not in str(body)
            assert cleared.call("GET","/request-logs/"+run_id)["request"]["runId"]==run_id
        term=urlencode({"q":sentinel})
        for endpoint in ("/request-logs?"+term,"/node-logs?"+term,"/runs","/request-logs"):
            assert not restricted.call("GET",endpoint)["items"]
        assert {r["runId"] for r in cleared.call("GET","/request-logs?"+term)["items"]}=={run,debug}
        for endpoint in (session,"/quality/requests/"+run,"/quality/requests?agentId="+agent):
            restricted.call("GET",endpoint,status=403)
            cleared.call("GET",endpoint)
        restricted.call("POST",session+"/turns",dict(id=uid(),message="再次退款"),status=403)
        # 无模型权限时模型凭证状态和提供方列表不作为默认资源披露。
        assert restricted.call("GET","/health")["models"]==[]
        assert restricted.call("GET","/model-capabilities")["nativeSchema"]=={}
        print("团队历史隔离、受限知识命中数量、原始调用、会话、SSE 与质量直达权限通过。")


if __name__=="__main__":
    run()

"""同一线上请求、调试、归档和双侧样本的检索与脱敏。仅使用测试库。"""
from urllib.parse import urlencode
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.runtime_support import request_of
import json


def main():
    with Lab() as lab:
        secret=uid().replace("-","")
        question="A1024 退款一直没来 password="+secret
        run=lab.turn(question)["runId"]
        lab.wait(run)
        req=request_of()
        req["input"]="A1024"
        debug=lab.rt.create(req)
        lab.rt.wait(debug)
        def find(**q):
            status,records=lab.rt.api("GET","/request-logs?"+urlencode(q))
            assert status==200,(status,records)
            assert secret not in json.dumps(records)
            return records
        assert {r["runId"] for r in find(q="A1024")["items"]}=={run,debug}
        assert find(q=secret)["items"]==[]
        assert find(agentId=lab.agent,q="退款一直没来")["items"][0]["trafficSource"]=="online"
        batch,case=uid(),uid()
        for table,key,parent,obj in [
                ("batches",batch,None,{"status":"completed"}),
                *[("cases",uid(),batch,{"caseId":case,"originalRunId":run,"side":s,"releaseId":lab.release,
                                "outputs":[{"text":"退款判分"}]}) for s in ("baseline","candidate")]]:
            lab.edit("INSERT INTO quality_"+table+" VALUES(?,?,?,'completed',1,1,1,?)",
                     (key,lab.agent,parent,json.dumps(obj,ensure_ascii=False)))
        assert [r['runId'] for r in find(q="退款判分")["items"]]==[case]
        page=find(q="A1024",limit=2)
        assert {r["runId"] for r in page["items"]}=={run,debug}
        assert find(q="A1024",cursor=page["nextCursor"])["items"][0]["originalRunId"]==run
        # 仅在此测试自己的临时 SQLite 镜像中模拟归档来源中断。恢复后应重新包含回归。
        lab.edit("ALTER TABLE quality_batches RENAME TO fixture_batches_offline")
        try:
            partial=find(q="A1024",limit=1)
            assert partial["unavailableSources"]==["replay"],partial
            tail=find(q="A1024",limit=1,cursor=partial["nextCursor"])
            assert {v["runId"] for v in partial["items"]+tail["items"]}=={debug,run}
            assert find(q=secret)["items"]==[]
        finally:
            lab.edit("ALTER TABLE fixture_batches_offline RENAME TO quality_batches")
        assert len(find(q="A1024")["items"])==3
        # 两个不同样本共享 12 位编号前缀，应分别展示，不能随意跳入第一条。
        second=case[:13]+uid()[13:]
        other=dict(caseId=second,originalRunId=run,side="candidate",releaseId=lab.release,
                   outputs=[{"text":"另一个样本"}])
        lab.edit("INSERT INTO quality_cases VALUES(?,?,?,'completed',1,1,1,?)",
                 (uid(),lab.agent,batch,json.dumps(other,ensure_ascii=False)))
        assert {r["runId"] for r in find(q=case[:13],source="replay")["items"]}=={case,second}
        assert [r["runId"] for r in find(q=case,source="replay")["items"]]==[case]
        lab.rt.end()
        lab.edit("UPDATE runs SET terminal_ms=terminal_ms-8*86400000 WHERE id=?",(run,))
        lab.rt.start()
        assert not find(q="A1024",source="online")["items"]
        assert not find(q="退款判分",source="replay")["items"]
        items=find(q=run,source="online")["items"]
        assert len(items)==1 and items[0]["archived"] and items[0]["runId"]==run,items
        assert find(q=secret)["items"]==[]
        print("同号去重、三来源、密文无命中、双侧折叠、归档替补和跨页均通过。")


if __name__=="__main__":
    main()

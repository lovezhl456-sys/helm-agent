"""回归只用原轮开始时的变量，缺证不能靠当前会话或模型猜测补齐。"""
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.standards import policy
from tests.support.quality.repairs import create, until, CHANGES


def run():
    with Lab() as lab:
        path="/agents/"+lab.agent
        items=[dict(itemId=k,title=t,condition="核对答复",judge="按证据",evidence="原会话",requiresSession=flag)
               for k,t,flag in [("order","同一笔订单",True),("tone","礼貌用语",False)]]
        lab.call("POST",path+"/standards/drafts",dict(generationMode="manual",
                 items=[dict(items[0],requiresSession="yes")]),code=400)
        draft=lab.call("POST",path+"/standards/drafts",dict(generationMode="manual",items=items))
        lab.call("POST",path+"/standards/drafts/"+draft["draftId"]+"/decisions",
                 dict(decision="approve",expectedRevision=draft["revision"]))
        policy(lab,repairMode="auto",gates=[dict(itemId="order",mode="must")])
        lab.model.answers["回归评测"]={"scores":[dict(itemId=i["itemId"],status="pass",reason="模拟评测") for i in items]}
        session=uid()
        rid=lab.turn("再看一下进度",session=session)["runId"]
        lab.wait(rid)
        def change(value):
            lab.edit("""UPDATE quality_steps SET doc=json_set(doc,'$.output.session',json_object('orderId',?))
                WHERE parent_id=? AND json_extract(doc,'$.type')='start'""",(value,rid))
        change("A1024")
        other=lab.turn("改看 B2048",session=session)["runId"]
        lab.wait(other)
        task=until(lab,"/repairs/"+create(lab,CHANGES[1],cases=[dict(runId=rid)])["repairId"],{"completed"})
        def replay():
            b=lab.call("POST",path+"/replays",dict(candidateId=task["candidateId"],baselineReleaseId=lab.release,
                     cases=[dict(runId=rid)],selectedNodes=["answer"]))
            url="/replays/"+b["batchId"]
            b=until(lab,url,{"completed"})
            return b,lab.call("GET",url+"/cases/"+b["cases"][0]["caseId"])
        batch,case=replay()
        for side in ("baseline","candidate"):
            first=next(s for s in case[side]["steps"] if s["type"]=="start")
            assert first["output"]["session"]["orderId"]=="A1024"
        lab.edit("""UPDATE quality_steps SET doc=json_remove(doc,'$.output.session')
            WHERE parent_id=? AND json_extract(doc,'$.type')='start'""",(rid,))
        batch,case=replay()
        for side in ("baseline","candidate"):
            scores={s["itemId"]:s["status"] for s in case[side]["scores"]}
            assert scores=={"order":"unknown","tone":"pass"},scores
        assert batch["gateDecision"]=="blocked"
        assert not lab.model.writes
        print("回归保留起始变量，缺证仅阻断会话依赖项，未调用写接口。")


if __name__=="__main__":
    run()

"""隔离测试评测标准、人审和整场深检。"""
import hashlib
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from quality_support import Lab, uid
from runtime_support import await_value


def policy(lab, **sections):
    path = f"/agents/{lab.agent}/policy"
    old = lab.call("GET", path)
    return lab.call("PUT", path, {"expectedRevision": old["revision"], "sections": sections})


def publish(lab, item="refund", **extra):
    base = f"/agents/{lab.agent}/standards/drafts"
    items = [{"itemId": item, "title": "核对退款状态", "condition": "询问退款时间",
              "judge": "核实实际到账时间", "evidence": ["退款回执"]}]
    draft = lab.call("POST", base, {"generationMode": "manual", "items": items})
    return lab.call("POST", base + "/" + draft["draftId"] + "/decisions",
                    {"decision": "approve", "expectedRevision": draft["revision"], **extra})


def end(lab, turn):
    return f"/agents/{lab.agent}/sessions/{turn['sessionKey']}/end"


def sample_population():
    """用固定业务会话号，独立按样本桶计算预期入选名单。"""
    with Lab() as lab:
        publish(lab)
        lab.model.answers["会话深检"] = {"findings":[]}
        sessions = ["sample-"+str(i) for i in range(100)]
        def packed(values):
            return json.dumps(values,separators=(",",":"),ensure_ascii=False).encode()
        def selected(session,seed):
            external = packed(["fixture","online","support",lab.agent,session])
            key = str(uuid.UUID(bytes=hashlib.md5(external).digest(),version=3))
            digest = hashlib.sha256(packed([lab.agent,key,seed])).hexdigest()
            return int(digest[:8],16)%10000 < 1000
        seed = next(str(i) for i in range(200) if sum(selected(s,str(i)) for s in sessions[10:])==9)
        expected = set(sessions[:10]) | {s for s in sessions[10:] if selected(s,seed)}
        policy(lab,inspection={"sampleBps":1000,"idleSec":900,"riskKeywords":["风险标记"],"sampleSeed":seed})
        def play(s):
            turn=lab.turn("风险标记" if s in sessions[:10] else "普通问题",session=s)
            lab.wait(turn["runId"])
            lab.call("POST",end(lab,turn),{"eventId":uid(),"lastTurnId":turn["turnId"]},source=True)
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(play,sessions))
        data=await_value(lambda:lab.call("GET",f"/inspections?agentId={lab.agent}&limit=100"),
                         lambda r:len(r["items"])==100 and all(x["status"] in ("completed","skipped","failed")
                                                              for x in r["items"]),timeout=45)
        result={r["sessionId"] for r in data["items"] if r["status"]=="completed" and r["deepCount"]==1}
        assert result==expected,(result^expected,data["summary"])
        assert data["summary"]["risk"]==10 and data["summary"]["random"]==9
        assert sum("会话深检" in p["messages"][0]["content"] for p in lab.model.posts)==19
        return data["summary"]


def historical_and_scope(lab):
    path=f"/agents/{lab.agent}/policy"
    old=lab.call("GET",path)["activeVersion"]
    policy(lab, inspection={"idleSec":900, "sampleBps":10000, "riskKeywords":[]},
           riskRules=[{"itemId":"refund2","evidenceType":"model","action":"rollback"}])
    independent=lab.new_agent()
    lab.register(independent)
    other=lab.call("GET",f"/agents/{independent}/policy")
    assert not other["activeVersion"] and not other["policy"]["riskRules"]
    session=uid()
    early=lab.turn("原标准下的退款",session=session)
    lab.wait(early["runId"])
    latest=publish(lab,"resolution")
    later=lab.turn("新标准下的处理",session=session)
    lab.wait(later["runId"])
    parallel=lab.turn(session=session,channel="other")
    lab.wait(parallel["runId"])
    assert parallel["sessionKey"]!=early["sessionKey"]
    lab.model.answers["会话深检"]={"scores":[
        {"itemId":"resolution","runId":later["runId"],"status":"pass","evidence":[{"message":"input"}]}],
        "findings":[
        {"itemId":"refund2","runId":early["runId"],"nodeId":"answer","status":"fail","evidence":[]},
        {"itemId":"refund2","runId":later["runId"],"nodeId":"answer","status":"fail","evidence":["不应套用旧标准"]}]}
    closed=lab.call("POST",end(lab,later),{"eventId":uid(),"lastTurnId":later["turnId"]},source=True)
    url="/inspections/"+closed["inspectionId"]
    detail=await_value(lambda:lab.call("GET",url),lambda row:row["status"]=="completed")
    assert detail["standardVersions"]==[old,latest["standardVersion"]],detail
    assert len(detail["findings"])==1 and detail["evidenceGap"]
    assert detail["turns"][1]["check"]["passedItems"]["resolution"]==[{"runId":later["runId"],"turnId":later["turnId"],"message":"input"}]
    issue=detail["findings"][0]
    assert issue["status"]=="unknown" and issue["action"]=="review" and not detail["repairIds"],issue
    def blocked():
        denied=lab.call("POST",f"/agents/{lab.agent}/repairs",dict(findingIds=[issue["findingId"]]),code=409)
        assert denied["error"]["code"]=="FINDING_REVIEW_REQUIRED"
        assert not lab.call("GET",url)["repairIds"]
    blocked()
    body={"expectedRevision":detail["revision"],"decision":"reject","findingId":issue["findingId"],"reason":"未附证据"}
    reviewed=lab.call("POST",url+"/reviews",body)
    blocked()
    assert lab.call("POST",url+"/reviews",body)["reviewId"]==reviewed["reviewId"]
    lab.call("POST",url+"/reviews",{**body,"decision":"confirm"},code=409)
    assert lab.call("GET",path+"?at="+latest["effectiveAt"])["activeVersion"]==latest["standardVersion"]
    other_turn=lab.turn(session=session,channel="other")
    lab.wait(other_turn["runId"])
    assert other_turn["sessionKey"]==parallel["sessionKey"]
    assert len(lab.call("GET","/inspections?agentId="+lab.agent+"&itemId=refund2")["items"])==1
    print("US2 分渠道会话、逐轮历史标准、Agent 配置隔离、无证据拦截和复核幂等通过")


def run():
    with Lab() as lab:
        path = f"/agents/{lab.agent}/policy"
        initial = lab.call("GET", path)
        policy(lab, inspection={"idleSec": 300, "sampleBps": 10000, "riskKeywords": ["投诉"]},
               repairMode="confirm")
        lab.call("PUT", path, {"expectedRevision": initial["revision"],
                               "sections": {"repairMode": "auto"}}, code=409)
        assert lab.call("GET", path)["policy"]["repairMode"] == "confirm"
        draft_path = f"/agents/{lab.agent}/standards/drafts"
        empty = lab.call("POST", draft_path, {"generationMode":"manual","items":[]})
        lab.call("POST",draft_path+"/"+empty["draftId"]+"/decisions",
                 {"expectedRevision":empty["revision"],"decision":"approve"},code=400)
        first = publish(lab)
        second = publish(lab, "refund2")
        assert first["standardVersion"] != second["standardVersion"]
        old = lab.call("GET", path + "?standardVersion=" + str(first["standardVersion"]))
        assert old["selectedStandard"]["items"][0]["itemId"] == "refund"
        lab.model.answers["评测标准草稿"] = {"items": [{"itemId": "review", "title": "核对",
                                              "judge": "按回执核验", "evidence": ["回执"]}]}
        draft = lab.call("POST", f"/agents/{lab.agent}/standards/drafts",
                         {"generationMode": "model", "sop": "需要实际回执"})
        generated = await_value(lambda: lab.call("GET", path + "?draftId=" + draft["draftId"]),
                                lambda x: x["draft"]["status"] in ("draft", "failed"))
        assert generated["draft"]["status"] == "draft", generated
        assert generated["activeVersion"] == second["standardVersion"]
        lab.model.answers["评测标准草稿"]={"items":[{"itemId":"bad","title":"缺证项","judge":"缺少来源"}]}
        broken=lab.call("POST",draft_path,{"generationMode":"model"})
        failure=await_value(lambda:lab.call("GET",path+"?draftId="+broken["draftId"]),
                            lambda x:x["draft"]["status"]=="failed")
        assert failure["draft"]["error"]["code"]=="INVALID_REQUEST" and failure["activeVersion"]==second["standardVersion"]
        lab.model.answers["会话深检"] = {"findings": []}
        session = uid()
        for i in range(8):
            turn = lab.turn("投诉还是处理中" if i in (1, 2) else f"查询 A-{i}", session=session)
            lab.wait(turn["runId"])
        url = "/inspections?agentId=" + lab.agent
        assert all(r.get("deepCount", 0) == 0 for r in lab.call("GET", url)["items"])
        lab.call("POST", end(lab, turn), {"eventId": uid(), "lastTurnId": uid()}, source=True, code=409)
        for _ in range(2):
            lab.call("POST", end(lab, turn), {"eventId": uid(), "lastTurnId": turn["turnId"]}, source=True)
        rows = await_value(lambda: lab.call("GET", url)["items"],
                           lambda rs: len(rs) == 1 and rs[0]["status"] in ("completed", "failed"))
        detail = lab.call("GET", "/inspections/" + rows[0]["inspectionId"])
        assert detail["status"] == "completed" and detail["deepCount"] == 1, detail
        assert len(detail["runIds"]) == 8 and "risk" in detail["reasons"], detail
        policy(lab, inspection={"idleSec": 1, "sampleBps": 10000})
        other = lab.turn("最后一条", session=uid())
        lab.wait(other["runId"])
        closed = await_value(lambda: lab.call("GET", url)["items"],
                            lambda rs: any(x.get("endReason") == "timeout" and
                                           x["status"] == "completed" for x in rs))
        assert len(closed) == 2
        print("US2 标准修订、八轮深检、结束去重与静默超时通过")
        historical_and_scope(lab)
    stats=sample_population()
    print("US2 全量规则 100 场，风险 10 场，其余随机抽中 9 场，深检 19 次")
    return stats


if __name__ == "__main__":
    run()

"""011 AC-020。独立数据副本、真实本地 BGE 与 JEP Python，只有对话和意图识别使用回环替身。"""
import json
import time
from tests.support.agent_workspace import graph
from tests.support.catalog.vectors import (
    ENCODER,
    PARAPHRASE,
    QUESTION,
    TARGET,
    UNRELATED,
    exhaustive,
    identity,
    seed,
)
from tests.support.quality.knowledge import asset
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.runtime_support import TERMINAL, await_value


def configure(lab):
    def api(method,path,body=None):
        return asset(lab,method,path,body)
    def new_lib(name):
        return api("POST","/knowledge-bases",dict(name=name))["id"]
    common,policy,other=map(new_lib,["通用须知","换货政策","换货政策 · 未绑定"])
    seed(lab.rt,policy)
    page=api("GET","/knowledge-bases/"+policy+"/chunks?page=201")
    assert page["total"]==12037 and page["chunks"][0]["id"]==identity(TARGET)
    api("POST","/knowledge-bases/"+other+"/faqs",dict(question=QUESTION,answer="不得使用的其他库",tags=["换货"],revision=1))
    scene,training=[api("POST","/catalog/knowledge/scenes",dict(name=name))["id"] for name in ("售后","培训")]
    for lib in (policy,other):
        api("PUT","/catalog/knowledge/items/"+lib+"/scenes",dict(expected=[],scenes=[scene]))
    category=api("POST","/catalog/knowledge/categories",dict(name="门店"))["id"]
    cfg=dict(name="换货客服",persona="使用换货核验并参考所选知识库。",opening="您好",libraries=[common],contentTags=["换货"])
    agent=lab.new_agent(cfg)
    ap="/agents/"+agent
    original=api("GET",ap)
    fid=uid()
    fp="/functions/"+fid
    def code(n):
        return dict(name="换货判定",code=f"def main(inputs): return {{'selected':{n}}}",
                    inputSchema={"type":"object","properties":{"text":{"type":"string"}},"required":["text"]},
                    outputSchema={"type":"object","properties":{"selected":{"type":"integer"}},"required":["selected"]})
    fn=api("POST","/functions",dict(id=fid,draft=code(1)))
    v1=api("POST",fp+"/publish",dict(revision=fn["revision"]))
    draft=api("PUT",fp,dict(revision=v1["revision"],draft=code(2)))
    v2=api("POST",fp+"/publish",dict(revision=draft["revision"]))
    assert (v1["latestVersion"],v2["latestVersion"])==(1,2)
    business=graph("换货核验","{{result.selected}}")
    business["nodes"].insert(1,dict(type="function",name="换货判定",id="judge",x=200,y=0,
        config=dict(functionId=fid,functionVersion="1",bindings={"text":{"source":"literal","value":"换货"}})))
    business["edges"][0]["to"]="judge"
    business["edges"].append({"id":"b","from":"judge","to":"out","port":"next"})
    biz=api("POST","/workflows",dict(graph=business))
    cfg.update(libraries=[common,policy],flows=[dict(workflowId=biz["id"],intent="exchange",description="用户办理换货",priority=5)])
    bound=api("PUT",ap,dict(config=cfg,revision=original["revision"]))
    assert bound["workflowId"]==original["workflowId"] and bound["workflowRevision"]>original["workflowRevision"]
    primary="/workflows/"+bound["workflowId"]
    form=api("GET",primary)
    nodes=form["graph"]["nodes"]
    recall=next(n["config"] for n in nodes if n["type"]=="recall")
    assert recall["libraries"]==[common,policy] and recall["contentTags"]==["换货"]
    compiled=[n["config"] for n in nodes if n["type"]=="function"]
    assert len(compiled)==1 and compiled[0]["functionId"]==fid and str(compiled[0]["functionVersion"])=="1",compiled
    release=lab.register(agent)
    def releases():
        return lab.call("GET",f"/agents/{agent}/releases")
    baseline=releases()
    original=api("GET",ap)
    api("POST","/catalog/knowledge/assign",dict(categoryId=category,items=[dict(id=policy,expected="")]))
    api("PUT","/catalog/knowledge/items/"+policy+"/scenes",dict(expected=[scene],scenes=[training]))
    assert api("GET",ap)==original and api("GET",primary)==form
    now=releases()
    for field in ("stableReleaseId","workflowRevision","agentRevision","dependencyDigest"):
        assert now[field]==baseline[field],field
    assert release==now["stableReleaseId"]
    return dict(agent=agent,libraryId=policy,unboundId=other,workflowId=bound["workflowId"],releaseId=release,
                workflowRevision=form["revision"],childId=biz["id"],functionId=fid)


def turns(lab,ids):
    rt=lab.rt
    lab.model.intent="exchange"
    ap="/agents/"+ids["agent"]
    session=asset(lab,"POST",ap+"/sessions",dict(id=uid()))
    checks=[]
    for q in (QUESTION,PARAPHRASE,UNRELATED):
        t=time.monotonic()
        rid=asset(lab,"POST",ap+"/sessions/"+session["id"]+"/turns",dict(id=uid(),message=q),expected=(202,))["runId"]
        snap=await_value(lambda:rt.snap(rid),lambda d:d["run"]["status"] in TERMINAL,timeout=180)
        elapsed=round(time.monotonic()-t,3)
        failures=[s for s in snap["nodes"] if s["state"]=="failed"]
        assert not failures and snap["run"]["status"]=="succeeded",(snap.get("error"),failures)
        which=rt.node(rid,"join")["routing"]
        assert which["kind"]=="intent" and which["selectedEdgeId"] in snap["takenEdges"]
        out=rt.node(rid,"recall")["output"]
        hits=out["hits"]
        expected=exhaustive(rt,ids["libraryId"],q,["换货"],3)
        assert [(h["id"],h["revision"],h["tags"]) for h in hits]==[item[1:] for item in expected]
        assert all(h["libraryId"]==ids["libraryId"] for h in hits)
        assert len(hits)==(0 if q==UNRELATED else 3)
        if q==QUESTION:
            wanted=next(h for h in hits if h["id"]==identity(TARGET))
            chunk=asset(lab,"GET","/knowledge-bases/"+wanted["libraryId"]+"/chunks/"+wanted["id"])
            assert chunk["source"]==wanted["source"]=="门店.csv" and chunk["line"]==wanted["line"]==4002
            assert chunk["tags"]==["换货"] and wanted["revision"]==chunk["revision"]
        ran=[x for x in snap["nodes"] if x["type"]=="function" and x["state"]=="succeeded"]
        assert len(ran)==1
        detail=rt.node(rid,ran[0]["nodeId"])
        assert detail["origin"]["workflowId"]==ids["childId"]
        called=detail["output"]["functionCall"]
        assert called["id"]==ids["functionId"] and called["version"]==1
        assert detail["output"]["result"]=={"selected":1} and ids["unboundId"] not in json.dumps(out)
        checks.append(dict(request=rid,hits=[h["id"] for h in hits],seconds=elapsed,version=called["version"]))
    rt.end()
    rt.start()
    assert checks[0]["hits"]==[h["id"] for h in rt.node(checks[0]["request"],"recall")["output"]["hits"]]
    return checks


if __name__=="__main__":
    test=Lab(seed=False)
    test.rt.extra_env["MODEL_UI_KNOWLEDGE_RUNTIME"]=str(ENCODER)
    with test as lab:
        ids=configure(lab)
        print(json.dumps(ids),flush=True)
        print(json.dumps(turns(lab,ids)),flush=True)

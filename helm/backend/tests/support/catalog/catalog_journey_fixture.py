"""011 AC020 的浏览器初始状态。函数由实际发布接口产生，使用独立库的 BGE，不访问外部模型。"""
from tests.support.agent_workspace import graph
from tests.support.catalog.vectors import QUESTION, TARGET, identity, seed
from tests.support.identity import uid


def populate(rt):
    assert rt.port not in (8080,8794)
    def api(path,body,method="POST"):
        code,item=rt.api(method,path,body,uid())
        assert code in (200,201),(path,code,str(item)[:230])
        return item
    def create(path,name,**extra):
        return api(path,dict(name=name,**extra))["id"]
    common,policy,other=[create("/knowledge-bases",name) for name in ["通用须知","换货政策","换货政策 · 未绑定"]]
    seed(rt,policy)
    api("/knowledge-bases/"+other+"/faqs",dict(question=QUESTION,answer="不得使用的其他库",tags=["换货"],revision=1))
    after,training=[create("/catalog/knowledge/scenes",name) for name in ["售后","培训"]]
    for item in (policy,other):
        api("/catalog/knowledge/items/"+item+"/scenes",dict(expected=[],scenes=[after]),"PUT")
    group=create("/catalog/agents/categories","客服")
    child=create("/catalog/agents/categories","售后",parentId=group)
    cfg=dict(name="换货客服",persona="使用换货核验并参考所选知识库。",opening="您好",libraries=[common],contentTags=["换货"])
    agent=api("/agents",dict(id=uid(),config=cfg,categoryId=child))
    f=uid()
    def code(n):
        return dict(name="换货判定",code=f"def main(inputs): return {{'selected':{n}}}",
          inputSchema={"type":"object","properties":{},"required":[]},
          outputSchema={"type":"object","properties":{"selected":{"type":"integer"}},"required":["selected"]})
    head=api("/functions",dict(id=f,draft=code(1)))
    v1=api("/functions/"+f+"/publish",dict(revision=head["revision"]))
    draft=api("/functions/"+f,dict(revision=v1["revision"],draft=code(2)),"PUT")
    v2=api("/functions/"+f+"/publish",dict(revision=draft["revision"]))
    assert v2["latestVersion"]==2
    biz=graph("换货核验","{{result.selected}}")
    biz["nodes"][-1]["x"]=500
    biz["nodes"].insert(1,dict(type="function",name="换货判定",id="judge",x=248,y=0,config={}))
    biz["edges"][0]["to"]="judge"
    biz["edges"].append({"id":"b","from":"judge","to":"out","port":"next"})
    saved=api("/workflows",dict(graph=biz))
    rt.mock.intent="flow_"+saved["id"]
    return dict(common=common,policy=policy,other=other,scene=after,training=training,category=child,
                agent=agent["id"],graph=agent["workflowId"],flow=saved["id"],function=f,chunk=identity(TARGET),question=QUESTION)

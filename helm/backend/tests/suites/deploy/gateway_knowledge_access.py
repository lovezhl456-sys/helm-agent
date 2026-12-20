"""隔离网关中的知识访问范围，覆盖库身份、来源、分页归属和共享引用的保密边界。"""
import argparse
import json
import secrets
from urllib.parse import urlencode
from tests.support.deploy.cluster import Cluster
from tests.support.deploy.gateway import Gateway
from tests.support.catalog.sheets import sheet
from tests.support.identity import uid
from tests.support.team import Member


def exercise(lab):
    base="/knowledge-bases"
    local,private=[lab.send(base,dict(name=name))["id"] for name in ("售后政策","内部政策")]
    visible=base+"/"+local
    hidden=base+"/"+private
    marker="隐藏内容-"+uid()
    lab.send(visible+"/import",sheet(1,[("A","尺码","公开说明")],tags=["换货"]))
    entry=lab.send(hidden+"/faqs",dict(question="内部问题",answer=marker,revision=1,tags=["内部"]))["id"]
    agent=lab.new_agent(dict(libraries=[local]))
    lab.register(agent)
    key=secrets.token_hex(24)
    lab.services.inside("from pathlib import Path; p=Path('/var/lib/helm/team-qa'); p.write_text("+repr(key)+");p.chmod(0o600)")
    lab.services.guarded=True
    lab.services.restart()
    lab.reset()
    owner=Member(lab,key)

    def add(name,grants,actions):
        issued=owner.call("POST","/team/members",dict(name=name,active=True,resources=grants,actions=actions),201)
        return Member(lab,issued["accessKey"])

    viewer=add("浏览",dict(knowledge=[local]),["view","debug"])
    editor=add("编辑",dict(knowledge=[local]),["view","edit","debug"])
    reviewer=add("复核",dict(knowledge=["*"],agents=["*"],workflows=["*"]),["view","edit","debug","review"])
    first=viewer.call("GET",visible+"/chunks")
    assert first["restrictedReferences"] and agent not in json.dumps(first)
    assert editor.call("GET",visible+"/chunks?"+urlencode(dict(snapshot=first["snapshot"])),status=409)["error"]["code"]=="PAGE_EXPIRED"
    assert [r["id"] for r in viewer.call("GET",base)["items"]]==[local]
    assert viewer.call("GET",visible+"/tags")["contentTags"]==["换货"]
    assert viewer.call("GET",visible+"/chunks/"+entry,status=404)["error"]["code"]=="CHUNK_NOT_FOUND"
    assert reviewer.call("GET",hidden+"/chunks/"+entry)["answer"]==marker
    for suffix in ["","/chunks","/chunks/"+entry,"/tags"]:
        answer=viewer.call("GET",hidden+suffix,status=403)
        assert marker not in json.dumps(answer,ensure_ascii=False)
    viewer.call("POST",hidden+"/search",dict(query="内部问题"),403)
    attempt=sheet(2,[("A","尺码","新说明")],replace=True)
    assert editor.call("POST",visible+"/preview",attempt)["identityColumn"]=="编号"
    editor.call("POST",visible+"/preview",dict(attempt,libraryId=private),400)
    editor.call("POST",hidden+"/preview",attempt,403)
    restricted=editor.call("POST",visible+"/import-preview",attempt)
    assert restricted["restrictedReferences"] and agent not in json.dumps(restricted)
    denied=editor.call("POST",visible+"/import",attempt,409)
    assert agent not in json.dumps(denied) and "agentId" not in denied["error"]
    token={"Idempotency-Key":uid()}
    submitted=reviewer.call("POST",visible+"/import-review",attempt,extra=token)
    assert submitted["agentId"]==agent
    editor.call("POST",visible+"/import-review",attempt,403,token)
    assert viewer.call("GET",visible+"/chunks")["revision"]==2
    print("library source=restricted, cross-library=404, hidden=403, stale snapshot=409, protected receipt=403",flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--nginx",default="nginx:stable-alpine")
    parser.add_argument("--backend",required=True)
    parser.add_argument("--frontend",required=True)
    parser.add_argument("--mysql")
    with Cluster(parser.parse_args()) as services:
        services.setup()
        services.migrate()
        lab=Gateway(services)
        exercise(lab)
        lab.client.close()

"""011 / 012 规模副本的逐页有序清单核对。只读 HTTP，拒绝连接桌面正式服务。"""
import hashlib
import json
from pathlib import Path
import re
import sys
import urllib.parse
import urllib.request

from catalog_picker_fixture import key


def scan(get):
    metrics={}
    for kind,group,word in [("functions",1,"函数"),("agents",2,"助手"),("knowledge",3,"知识库"),
                          ("workflows",4,"工作流"),("chunks",1,"")]:
        is_chunks=kind=="chunks"
        base=("/knowledge-bases/"+key(3,1)+"/chunks") if is_chunks else "/catalog/"+kind+"/items"
        common={"sort":"id"}
        if word:common["q"]=word
        if kind=="workflows":common.update(kind="scenario",type="ordinary")
        def query(**opts):return get(base+"?"+urllib.parse.urlencode({**common,**opts}))
        rows="chunks" if is_chunks else "items"
        ids=[];token="start"
        for page in range(1,242):
            data=query(page=page) if is_chunks and page==1 else query(page=page,snapshot=token)
            assert data["page"]==page and data["total"]==12037 and data["pages"]==241,(kind,page,data.get("total"))
            token=data.get("snapshot")
            assert token,kind
            batch=[x["id"] for x in data[rows]]
            expected=[key(group,i) for i in range((page-1)*50+1,min(12037,page*50)+1)]
            assert batch==expected,(kind,page,batch[:1],expected[:1],len(batch))
            ids.extend(batch)
        assert len(set(ids))==12037 and len(ids)==12037
        unique=query(q="独有词%_退款" if is_chunks else word+"10001")
        assert unique["total"]==1 and unique[rows][0]["id"]==ids[10000],kind
        assert query(q="不存在的记录-zz-0")["total"]==0
        for size in (20,100):
            n=(12037+size-1)//size
            last=query(page=n,**{("pageSize" if is_chunks else "size"):size})
            assert len(last[rows])==12037%size and last[rows][-1]["id"]==ids[-1]
        metrics[kind]={"pages":241,"items":len(ids),"firstOn201":ids[10000],"lastPage":len(batch),
            "sha256":hashlib.sha256("\n".join(ids).encode("ascii")).hexdigest()}
        print(kind,metrics[kind],flush=True)
    return metrics


def http(origin):
    if not re.fullmatch(r"http://127\.0\.0\.1:\d+",origin) or origin.endswith((":8080",":8794")):
        raise RuntimeError("仅接受本机隔离验收站点")
    with urllib.request.urlopen(origin+"/fixture/refund",timeout=5) as r:
        assert r.status==200 and r.headers.get_content_type()=="application/json"
    def get(path):
        with urllib.request.urlopen(origin+"/api/model-ui/v1"+path,timeout=12) as r:
            assert r.status==200
            return json.load(r)
    return scan(get)


if __name__=="__main__":
    result=http(sys.argv[1])
    if len(sys.argv)>2:Path(sys.argv[2]).write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")

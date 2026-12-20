"""选择器性能样本，使用本地临时快照，函数版本只供目录浏览，不执行其代码。"""
import json
import sqlite3
from contextlib import closing

from tests.support.agent_workspace import graph
from tests.support.catalog.catalog_fixture import populate as seed


def key(group, n):
    return f"{group}0000000-0000-4000-8000-{n:012d}"


def populate(runtime):
    seed(runtime)
    with closing(sqlite3.connect(runtime.dir/"workflows.sqlite3")) as c:
        # 函数目录快照只模拟已发布定义。实际 v1/v2 发布由独立跨入口测试执行。
        c.execute("UPDATE functions SET latest=1")
        c.execute("INSERT INTO function_versions SELECT id,1,draft,'{}',0 FROM functions")
        c.executemany("INSERT INTO workflows(id,name,revision,graph_json,graph_hash,create_hash,created_ms,updated_ms) VALUES(?,?,1,?,?,?,0,0)",
            ((key(6,i),f"前置{i:05d}",json.dumps(dict(graph(f"前置{i:05d}","原问题"),workflowType="general",outputKey="result"+str(i))),str(i),str(i)) for i in range(1,12038)))
        # 在 10,001 分类树中准备一个 1,001 项宽分支，保留 10001 的唯一查找词。
        c.execute("UPDATE catalog_categories SET parent_id=(SELECT id FROM catalog_categories WHERE name='分类00001') WHERE name BETWEEN '分类09001' AND '分类10001'")
        c.commit()
    steps=[
        ("begin","start",{}),
        ("kb","knowledge",dict(libraryId=key(3,1),query="{{question}}",topK="3")),
        ("fn","function",dict(functionId=key(1,1),functionVersion="1",bindings={})),
        ("slot","flowSlot",dict(workflowId=key(4,1),inputTemplate="{{question}}")),
        ("end","end",dict(template="完成"))]
    nodes=[dict(id=node,type=kind,config=config,name=node,x=i*230,y=150) for i,(node,kind,config) in enumerate(steps)]
    edges=[{"id":"e"+str(i),"port":"next","from":prior["id"],"to":current["id"]} for i,(prior,current) in enumerate(zip(nodes,nodes[1:]))]
    status,data=runtime.api("POST","/workflows",{"graph":dict(version=1,name="选择器验收图",nodes=nodes,edges=edges)},key(7,1))
    assert status==201,(status,data)

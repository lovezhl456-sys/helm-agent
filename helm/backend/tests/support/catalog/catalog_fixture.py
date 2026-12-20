"""只供 browser_fixture.py --directory 使用，按稳定编号填充隔离库。"""
from contextlib import closing
from types import SimpleNamespace
import json
import sqlite3
from tests.support.agent_workspace import graph
from tests.support.catalog.directory import seed_directory
from tests.support.catalog.chunks import seed


def populate(runtime):
    seed_directory(runtime)
    main="20000000-0000-4000-8000-000000000001"
    status,a=runtime.api("POST","/agents",{"id":main,"config":{"name":"助手00001","persona":"根据资料核对订单"}})
    assert status==201
    ids=range(1,12038)
    def key(group,i):
        return f"{group}0000000-0000-4000-8000-{i:012d}"
    def draft(i):
        obj={"type":"object","properties":{},"required":[]}
        return json.dumps(dict(name=f"函数{i:05d}",code="def main(inputs): return {}",inputSchema=obj,outputSchema=obj))
    with closing(sqlite3.connect(runtime.dir/"workflows.sqlite3")) as c:
        c.executemany("INSERT INTO kb_libraries VALUES(?,?,1,0)",[(key(3,i),f"知识库{i:05d}") for i in ids])
        c.executemany("UPDATE functions SET draft=? WHERE id=?",((draft(i),key(1,i)) for i in ids))
        c.executemany("INSERT INTO workflows(id,name,revision,graph_json,graph_hash,create_hash,created_ms,updated_ms) VALUES(?,?,1,?,?,?,0,0)",
            ((key(4,i),f"工作流{i:05d}",json.dumps(graph(f"工作流{i:05d}",f"回执{i:05d}")),str(i),str(i)) for i in ids))
        # 主图作为独立关联保存。可交互的基准 Agent 始终由真实创建接口生成。
        c.executemany("""INSERT INTO workflows(id,name,revision,graph_json,graph_hash,create_hash,created_ms,updated_ms)
            SELECT ?,?,revision,graph_json,graph_hash,create_hash,0,0 FROM workflows WHERE id=?""",
            ((key(5,i),f"副本{i:05d}",a["workflowId"]) for i in ids if i>1))
        c.executemany("""INSERT INTO agents SELECT ?,?,json_set(config,'$.name',?),revision,template_revision,
            template_graph,applied_revision,create_hash,0 FROM agents WHERE id=?""",
            ((key(2,i),key(5,i),f"助手{i:05d}",main) for i in ids if i>1))
        c.commit()
    seed(SimpleNamespace(rt=runtime),key(3,1))

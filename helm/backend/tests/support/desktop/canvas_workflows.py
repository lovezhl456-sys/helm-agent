"""为编辑器生成指定规模的线性工作流。"""
from tests.support.workflow import check_api, edge, node
from tests.support.identity import uid


def workflow(lab, count):
    nodes = [node("start", "start", dict(sample="测试"))]
    nodes.extend(node("step"+str(n), "prompt", dict(template="处理{{question}}")) for n in range(1, count-1))
    nodes.append(node("end", "end", dict(template="结束")))
    for n, item in enumerate(nodes):
        item.update(x=240*n, y=150)
    graph = dict(version=1, name="键盘验收 "+str(count), nodes=nodes,
                 edges=[edge(a["id"], b["id"]) for a, b in zip(nodes, nodes[1:])])
    return check_api(lab, "POST", "/workflows", dict(graph=graph), 201, uid())["id"]

"""准备审批工作流、旧版别名以及会话变量并核对派发。"""
import json
from tests.support.workflow import edge, node
from tests.support.mysql_support import dbsql
from tests.support.identity import uid


SCOPES = {"workflow": "vars", "message": "message", "session": "session"}


def save(lab, url, body):
    code, result = lab.rt.api("POST", url, body, uid())
    assert code == 201, (url, code, result)
    return result


def api_body(lab, method="POST", alias="lookupInfo"):
    write = method == "POST"
    return dict(id=uid(), definition=dict(
        name="测试查单" if not write else "测试提交", method=method, url=lab.model.url + "/fake-action",
        auth={"mode": "none"},
        inputs=[{"name": "order", "in": "body", "type": "string", "target": "order"}] if write else [],
        outputs=[dict(name="result", type="string", path="status")] if write else
                [dict(name=alias, type="object", path="$")]))


def workflow(lab, nodes, edges=None):
    if edges is None:
        edges = [edge(a["id"], b["id"]) for a, b in zip(nodes, nodes[1:])]
    return save(lab, "/workflows", {"graph": dict(version=1, name="测试订单处理", nodes=nodes, edges=edges)})["id"]


def register(lab, flows):
    selected = [dict(workflowId=wf, intent=name, priority=10+i, description="测试 " + name)
                for i, (name, wf) in enumerate(flows.items())]
    lab.agent = lab.new_agent(dict(name="测试订单助手", flows=selected))
    lab.release = lab.register(lab.agent)
    lab.model.intent = next(iter(flows))
    lab.model.reply = "本次处理结束"


def writer(ref, path):
    return node("send", "api", dict(apiId=ref, bindings={"order": dict(source="variable", path=path)}))


def variable(key, scope, value, name="order"):
    return node(key, "variable", dict(key=name, scope=scope, value=value))


def branch_graph(ref, scope, reverse=False, *, approve=True, second_write=False):
    path = SCOPES[scope] + ".order"
    branches = ["check" if approve else "correction", "other"]
    if reverse:
        branches.reverse()
    nodes = [node("input", "start"), variable("original", scope, "A1024"), variable("correction", scope, "B2048"),
             variable("other", scope, "C3072") if second_write else node("other", "prompt", dict(template="附加说明")),
             node("join", "merge"), writer(ref, path), node("out", "end", dict(template="{{apiResult.result}}"))]
    edges = [edge("input", "original"), edge("original", "correction"), edge("original", "other"),
             *[edge(b, "join") for b in branches], edge("join", "send"), edge("send", "out")]
    if approve:
        nodes.append(node("check", "human", dict(message="请核对本次订单 {{" + path + "}}")))
        edges.append(edge("correction", "check"))
    return nodes, edges


def start(lab):
    return lab.turn("请改为 B2048", session=uid(), userId="user-one")["runId"]


def pending(lab, rid):
    snap = lab.rt.wait(rid, {"waiting_approval", "failed", "succeeded"})
    assert snap["run"]["status"] == "waiting_approval", snap.get("error")
    preview = snap["pendingApproval"]
    assert 'B2048' in preview["prompt"] and 'POST' in preview["prompt"] and '修订 1' in preview["prompt"], preview
    return preview


def approved(lab, rid, preview, expected=None):
    before = len(lab.model.writes)
    ident = preview["approvalId"]
    assert lab.rt.decide(rid, ident, "approve")[0] == 200
    detail = lab.wait(rid)
    assert lab.rt.decide(rid, ident, "approve")[0] == 200
    writes = lab.model.writes[before:]
    if expected is None:
        assert detail["request"]["error"]["code"] == "APPROVAL_ACTION_CHANGED", detail["request"].get("error")
        assert not writes and not [c for c in detail["calls"] if c["type"] == "api"]
    else:
        assert detail["request"]["status"] == "succeeded", detail["request"].get("error")
        assert writes == [{"order": expected}], writes
    return detail


def legacy_alias(lab, alias):
    """模拟旧修订，只改隔离库中的测试接口，保留应用层现行校验。"""
    body = api_body(lab, "GET")
    old = save(lab, "/http-apis", body)
    old.pop("outputScope")
    old["outputs"][0]["name"] = alias
    definition = json.dumps(old, ensure_ascii=False)
    if getattr(lab.rt, "mydb", None):
        assert lab.rt.mydb.startswith("qa_")
        dbsql("UPDATE http_asset_versions SET definition=CONVERT(0x" + definition.encode().hex()
              + " USING utf8mb4) WHERE id='" + old["id"] + "' AND revision=1", lab.rt.mydb)
    else:
        lab.edit("UPDATE http_asset_versions SET definition=? WHERE id=? AND revision=1", (definition, old["id"]))
    return old["id"]

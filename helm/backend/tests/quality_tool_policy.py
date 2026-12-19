"""发布与升级子流程时按固定的模型和工具约束执行，所有业务操作都由回环替身计数。"""
import json

from agent_workspace import graph
from authoring_fixture import AuthoringFixture
from quality_review_knowledge import asset, prepare
from quality_support import Lab
from quality_us4 import create, until
from runtime_support import await_value
from team_acceptance import Member, enable

PRIMARY = "deepseek/deepseek-flash"
BACKUP = "deepseek/deepseek-v4-pro"
OTHER = "openai/gpt-6.2-sol"
NEW_BACKUP = "openai/gpt-6.2-astra"
REQUIRED = {"mode": "required", "batchSize": 1}
RECEIPT = {"mode": "receipt", "valuePath": "/content/0/text"}


def release(lab, key):
    return json.loads(lab.sql("SELECT doc FROM quality_releases WHERE id=?", (key,))[0][0])


def models(snapshot):
    return {d["resourceId"] for d in snapshot["dependencies"] if d["objectKind"] == "model"}


def prepare_child(lab, tool):
    service = asset(lab, "POST", "/mcp/servers", {
        "name": "版本回执", "endpoint": tool.url + "/mcp", "token": "test-mcp-credential", "tools": [tool.echo]})
    child = graph("工具要求升级", "{{text}}")
    child["nodes"].insert(1, dict(id="check", name="查询", type="llm", x=100, y=0, config={
        "instruction": "回执校验示例", "template": "{{question}}", "format": "plain",
        "mcpTools": [service["id"] + "/echo"], "toolCallMode": "strict", "backupModelId": BACKUP,
        "toolPolicy": REQUIRED}))
    child["edges"][0]["to"] = "check"
    child["edges"].append({"id": "b", "port": "next", "from": "check", "to": "out"})
    saved = asset(lab, "POST", "/workflows", {"graph": child})
    prepare(lab, dict(flows=[dict(workflowId=saved["id"], intent="refund", priority=1, description="退款")]))
    lab.model.intent = "refund"
    lab.model.tool = True
    lab.model.reply = "工具已收到 测试回执"
    lab.model.answers["模拟工具"] = {"content": [{"type": "text", "text": lab.model.reply}], "isError": False}
    return service["id"], saved, child


def candidate(lab, patch, run, failure=None, policy_node=None):
    job = create(lab, patch, cases=[dict(runId=run)])
    row = until(lab, "/repairs/" + job["repairId"], {"failed" if failure else "completed"})
    if failure:
        assert row["error"]["code"] == failure and not row.get("candidateId"), row.get("error")
        return
    built = lab.call("GET", "/candidates/" + row["candidateId"])
    assert built["validation"]["valid"]
    batch = "/replays/" + row["lastBatchId"]
    sample = lab.call("GET", batch)["cases"][0]["caseId"]
    case = lab.call("GET", batch + "/cases/" + sample)
    for side in ("baseline", "candidate"):
        assert not case[side].get("error"), (side, case[side]["error"]["code"])
    if policy_node:
        # 不强制重跑：请求正文未变，只有本地工具要求变了。旧决策只可供基线复用。
        manual = lab.call("POST", f"/agents/{lab.agent}/replays", dict(candidateId=row["candidateId"],
                          baselineReleaseId=lab.release, cases=[dict(runId=run)], selectedNodes=[]))
        root = "/replays/" + manual["batchId"]
        sample = until(lab, root, {"completed"})["cases"][0]["caseId"]
        compare = lab.call("GET", root + "/cases/" + sample)
        for side, expected in (("baseline", "history"), ("candidate", "executed")):
            assert not compare[side].get("error"), compare[side].get("error")
            model = next(d for d in compare[side]["decisions"] if d["nodeId"] == policy_node and d["type"] == "llm")
            assert model["inputMd5"] == model["historicalInputMd5"]
            assert model["resultSource"] == expected, (side, model["reason"], model["resultSource"])
    return release(lab, built["releaseId"])


def permissions(lab, flow_id, server, run, child, patch):
    owner = Member(lab.rt, enable(lab.rt))

    def grant(name, models):
        scope = dict(agents=[lab.agent], workflows=[flow_id], mcp=[server], models=models)
        created = owner.call("POST", "/team/members", dict(
            name=name, active=True, actions=["view", "edit", "evidence"], resources=scope), 201)
        return Member(lab.rt, created["accessKey"])

    endpoint = "/quality/agents/" + lab.agent
    version = endpoint + "/versions?releaseId=" + lab.release
    request = "/quality/requests/" + run
    # 同一版中主模型来自冻结时的默认设置，备用来自子图，缺一项均不得查看。
    for denied in (grant("缺主模型", [BACKUP, OTHER]), grant("缺备用模型", [PRIMARY, OTHER])):
        for url in (version, request):
            assert denied.call("GET", url, status=403)["error"]["code"] == "TEAM_DENIED"
    editor = grant("仅含当前版本模型", [PRIMARY, BACKUP, OTHER])
    assert models(editor.call("GET", version)) == {PRIMARY, BACKUP}
    assert editor.call("GET", request)["request"]["runId"] == run
    body = dict(baseReleaseId=lab.release, dependencySelection=patch, cases=[dict(runId=run)])

    def submit(member):
        created = member.call("POST", endpoint + "/repairs", body, 202)
        return await_value(lambda: member.call("GET", "/quality/repairs/" + created["repairId"]),
                           lambda row: row["status"] in {"completed", "failed"}, timeout=35)

    # 工作线程也必须核对升级后的子图，新备用已配置与否不应影响无权成员看到的结果。
    allowed = grant("允许升级后的模型", [PRIMARY, BACKUP, OTHER, NEW_BACKUP, "deepseek/not-configured"])

    def denied_upgrade():
        refused = submit(editor)
        assert refused["error"]["code"] == "TEAM_DENIED" and not refused.get("candidateId")

    denied_upgrade()
    child["nodes"][1]["config"]["backupModelId"] = NEW_BACKUP
    saved = allowed.call("PUT", "/workflows/" + flow_id, dict(graph=child, revision=patch["after"]))
    patch["after"] = saved["revision"]
    denied_upgrade()
    assert submit(allowed)["status"] == "completed"


def check(lab, tool):
    server, flow, child = prepare_child(lab, tool)
    base = release(lab, lab.release)
    node = next(n["id"] for n in base["graph"]["nodes"] if n["config"].get("origin", {}).get("nodeId") == "check")
    pin = base["profile"]["nodes"][node]
    assert pin["toolCallMode"] == "strict" and pin["toolPolicy"] == REQUIRED
    assert pin["id"] == PRIMARY and pin["backup"]["id"] == BACKUP and pin["backup"]["fingerprint"]
    assert models(base) == {PRIMARY, BACKUP}
    run = lab.turn("退款")["runId"]
    assert lab.wait(run)["request"]["status"] == "succeeded" and len(tool.calls) == 1

    # 从同一旧发布物作对照。服务端默认模型发生变化也不能带动候选的主模型切换。
    config = json.loads((lab.rt.dir / "model.json").read_text())
    config["default_model"] = BACKUP
    lab.rt.write_config(config)
    cfg = child["nodes"][1]["config"]

    def update():
        saved = asset(lab, "PUT", "/workflows/" + flow["id"], dict(graph=child, revision=flow["revision"]))
        flow["revision"] = saved["revision"]
        return dict(objectKind="workflow", resourceId=flow["id"], fieldPath="workflowRevision", after=saved["revision"])

    cfg.update(backupModelId=OTHER, toolPolicy=RECEIPT)
    changed = candidate(lab, update(), run, policy_node=node)
    bound = changed["profile"]["nodes"][node]
    assert bound["toolPolicy"] == RECEIPT and bound["backup"]["id"] == OTHER and bound["backup"]["fingerprint"]
    assert bound["id"] == PRIMARY and bound["fingerprint"] == pin["fingerprint"]
    assert models(changed) == {PRIMARY, OTHER}
    version = lab.call("GET", f"/agents/{lab.agent}/versions?releaseId={changed['id']}")
    assert models(version) == models(changed) and "profile" not in version
    summary = json.dumps(version["comparison"], ensure_ascii=False)
    assert "备用模型" in summary and "校验业务回执" in summary and pin["fingerprint"] not in summary

    # 同一节点的配置被清空时，不能把基线的严格模式、备用或执行要求带入该候选。
    cfg.pop("backupModelId")
    cfg.pop("toolPolicy")
    cfg["toolCallMode"] = "compat"
    ordinary = candidate(lab, update(), run, policy_node=node)
    assert ordinary["profile"]["nodes"][node] == {k: pin[k] for k in ("id", "fingerprint")}
    assert not models(ordinary)
    cfg.update(toolCallMode="strict", backupModelId="deepseek/not-configured", toolPolicy=REQUIRED)
    invalid = update()
    candidate(lab, invalid, run, "MODEL_NOT_CONFIGURED")

    # 局部文档引用可校验；不能为候选加载网络引用。
    schema = {"type": "object", "properties": {"text": {"$ref": "#/$defs/v"}},
              "$defs": {"v": {"type": "string", "minLength": 1}}, "required": ["text"]}
    edit = dict(objectKind="mcp", resourceId=server, toolName="echo", fieldPath="inputSchema", nodeId=node, after=schema)
    revised = candidate(lab, edit, run)
    assert revised["profile"]["mcpPinned"][server]["tools"][0]["inputSchema"] == schema
    schema["properties"]["text"]["$ref"] = "https://example.invalid/missing"
    candidate(lab, edit, run, "CHANGE_INVALID")
    permissions(lab, flow["id"], server, run, child, invalid)
    assert release(lab, lab.release) == base and len(tool.calls) == 1
    print("质量发布和子流程升级保留主模型指纹，按修订切换或清除备用模型和执行要求。"
          "版本、请求证据与后台候选均校验主备权限，回放未派发真实工具。")


def run():
    fixture = AuthoringFixture()
    try:
        with Lab(seed=False) as lab:
            check(lab, fixture)
    finally:
        fixture.close()


if __name__ == "__main__":
    run()

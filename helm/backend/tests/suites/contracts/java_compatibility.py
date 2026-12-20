"""重跑 006 的同版本数据库迁移验收，核对旧 Rust 数据、接口和在途任务。

在 helm/backend 下运行：
    python3 -m tests.suites.contracts.java_compatibility <旧版Rust验收程序> --java-jar <006版本Java服务JAR>
Rust 验收程序须启用 acceptance-probes。也可显式传入提供匹配 Java 版本的测试启动器。
所有服务和模型替身仅使用测试创建的临时目录和本机随机端口。
"""
import argparse
import copy
import json
import shutil
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

from tests.support.runtime_support import (
    FIXTURES,
    ROOT,
    Mock,
    Runtime,
    TERMINAL,
    await_value,
    human_graph,
    model_graph,
    request_of,
)


@dataclass
class Definition:
    key: str
    graph: dict
    deleted: bool = False


@dataclass
class StoredRun:
    name: str
    id: str
    key: str
    request: dict


def equal_json(expected, actual, path):
    """数值按 JSON 数值语义比较，同时区分 boolean、null、数组顺序和缺失字段。"""
    if type(expected) in (float, int) and type(actual) in (float, int):
        if expected != actual:
            raise AssertionError(f"{path}: 数值 {expected!r} != {actual!r}")
        return
    if type(expected) is not type(actual):
        raise AssertionError(f"{path}: {type(expected).__name__} != {type(actual).__name__}")
    if isinstance(expected, dict):
        if expected.keys() != actual.keys():
            raise AssertionError(f"{path}: 缺少 {sorted(expected.keys()-actual.keys())}，额外 {sorted(actual.keys()-expected.keys())}")
        for key in expected:
            equal_json(expected[key], actual[key], f"{path}/{key}")
    elif isinstance(expected, list):
        if len(expected) != len(actual):
            raise AssertionError(f"{path}: 数量 {len(expected)} != {len(actual)}")
        for index, (a, b) in enumerate(zip(expected, actual)):
            equal_json(a, b, f"{path}/{index}")
    elif expected != actual:
        raise AssertionError(f"{path}: {expected!r} != {actual!r}")


def api(rt, method, path, body=None, key=None, expected=200):
    status, value = rt.api(method, path, body, key)
    assert status == expected, (method, path, status, value)
    return value


def define(rt, graph):
    key = str(uuid.uuid4())
    result = api(rt, "POST", "/workflows", {"graph": graph}, key, 201)
    assert result["id"] == key and result["revision"] == 1
    return Definition(key, graph)


def submit(rt, name, request):
    key = str(uuid.uuid4())
    result = api(rt, "POST", "/runs", request, key, 202)
    return StoredRun(name, result["runId"], key, request)


def seed(rt, mock):
    defs, runs = {}, []
    for case in FIXTURES:
        name, override = case["id"], case.get("serverExpected", {})
        original = request_of(name)
        if "http" in override:
            status, response = rt.submit(original)
            assert (status, response["error"]["code"]) == (override["http"], override["error"])
            continue
        graph = copy.deepcopy(original["graph"])
        # 工作流管理要求定义名有效，匿名运行本身允许空白名并使用标准默认名称。
        if not graph.get("name", "").strip():
            graph["name"] = "未命名工作流"
        definition = defs[name] = define(rt, graph)
        if "browserBaseline" not in case:
            continue
        mock.text = case.get("stubReply", "隔离模型替身")
        req = dict(original, workflowId=definition.key, workflowRevision=1)
        run = submit(rt, name, req)
        snap = rt.wait(run.id, TERMINAL | {"waiting_approval"})
        if snap["pendingApproval"]:
            decision = "approve" if case["approve"] else "reject"
            assert rt.decide(run.id, snap["pendingApproval"]["approvalId"], decision)[0] == 200
            snap = rt.wait(run.id)
        assert snap["run"]["status"] == override.get("status", case["browserBaseline"]["status"]), name
        runs.append(run)

    # 保存带转向点、条件断点、模型选项与 MCP 引用的历史画布，只检验内容和创建指纹。
    graph = model_graph(provider="openai", model="fixture-model", effort="high", fast=True)["graph"]
    graph["name"] = "带断点和 MCP 引用的历史草稿"
    graph["edges"][0].update(points=[{"x": -0.125, "y": 42.5}], breakpoint={
        "mode": "condition", "field": "vars.条目.1.姓名", "op": "eq", "value": "甲"
    })
    graph["nodes"][1]["config"]["mcpTools"] = [str(uuid.uuid4()) + "/query_order"]
    defs["mcp-draft"] = define(rt, graph)

    archived = defs["minimal"]
    old = api(rt, "PATCH", "/workflows/" + archived.key, {"revision": 1, "name": "曾重命名的流程"})
    assert old["revision"] == 2
    api(rt, "DELETE", "/workflows/" + archived.key, {"revision": 2})
    archived.deleted = True

    approval = submit(rt, "pending-approval", human_graph())
    pending = rt.wait(approval.id, {"waiting_approval"})["pendingApproval"]["approvalId"]
    request = request_of()
    request["graph"]["edges"][0].update(points=[{"x": 103, "y": -52.5}], breakpoint={"mode": "always"})
    paused = submit(rt, "pending-breakpoint", request)
    await_value(lambda: rt.snap(paused.id), lambda s: (s["pendingBreakpoint"] or {}).get("edgeId") == "e1")
    return defs, runs, approval, pending, paused


def baseline(rt, definitions, runs, approval, paused):
    paths = ["/workflows?limit=100", "/workflows?limit=2"]
    first = api(rt, "GET", paths[-1])
    paths.append("/workflows?" + urlencode({"limit": 2, "cursor": first["nextCursor"]}))
    for definition in definitions.values():
        if not definition.deleted:
            paths.append("/workflows/" + definition.key)
    for run in runs:
        path = "/runs/" + run.id
        graph = run.request["graph"]
        paths.extend([path, path + "/timeline?limit=100",
                      "/runs?workflowId=" + run.request["workflowId"],
                      "/node-logs?runId=" + run.id,
                      "/request-logs?workflowId=" + run.request["workflowId"],
                      "/request-logs/" + run.id])
        paths.extend(path + "/nodes/" + n["id"] for n in graph["nodes"])
    # 等待中的请求和节点列表带实时持续时间，此处取完整稳定快照和事件，避免冻结或忽略历史字段。
    for run in [approval, paused]:
        paths.extend(["/runs/" + run.id, "/runs/" + run.id + "/timeline?limit=100"])
    return {path: api(rt, "GET", path) for path in paths}


def counts(rt):
    tables = ["workflows", "runs", "run_nodes", "run_events", "taken_edges", "approvals", "model_calls"]
    return {t: rt.sql("SELECT COUNT(*) FROM " + t)[0][0] for t in tables}


def validation_responses(rt):
    wrong_edges = {
        "null-points": {"points": None},
        "point-coordinates": {"points": [{"x": "1", "y": 0}]},
        "point-count": {"points": [{"x": 0, "y": 0}] * 65},
        "breakpoint-field": {"breakpoint": {"mode": "condition", "field": "vars.constructor", "op": "exists"}},
        "breakpoint-schema": {"breakpoint": {"mode": "condition", "op": "exists"}},
        "breakpoint-number": {"breakpoint": {"mode": "condition", "field": "n", "op": "lt", "value": "Infinity"}},
    }
    one_ref = str(uuid.UUID(int=1)) + "/lookup"
    wrong_models = {
        "mcp-ref": {"mcpTools": ["bad-id/lookup"]},
        "mcp-duplicate": {"mcpTools": [one_ref, one_ref]},
        "model-id": {"modelId": "unsupported/local"},
        "effort": {"reasoningEffort": "ultra"},
        "fast-boolean": {"fastMode": "true"},
    }
    requests = {}
    for case, update in wrong_edges.items():
        request = request_of()
        request["graph"]["edges"][0].update(update)
        requests[case] = request
    for case, update in wrong_models.items():
        request = model_graph()
        request["graph"]["nodes"][1]["config"].update(update)
        requests[case] = request
    result = {}
    for case, request in requests.items():
        status, data = rt.submit(request)
        error = data["error"]
        assert status == 422 and error["code"] == "GRAPH_INVALID" and error["path"].startswith("graph."), (case, data)
        result[case] = data
    return result


def verify_replay(rt, definitions, runs):
    for item in definitions.values():
        response = api(rt, "POST", "/workflows", {"graph": item.graph}, item.key, 404 if item.deleted else 200)
        if not item.deleted:
            assert response["id"] == item.key
    for run in runs:
        # 刻意以不同的对象键顺序再次发送，节点与边数组保持原顺序。
        req = json.loads(json.dumps(run.request, ensure_ascii=False, sort_keys=True))
        result = api(rt, "POST", "/runs", req, run.key)
        assert result["runId"] == run.id, run.name
    model = next(r for r in runs if r.name == "support-order")
    with ThreadPoolExecutor(2) as pool:
        duplicates = list(pool.map(lambda _: rt.api("POST", "/runs", model.request, model.key), range(2)))
    assert all(code == 200 and data["runId"] == model.id for code, data in duplicates)
    changed = dict(model.request, input=model.request["input"] + "x")
    conflict = api(rt, "POST", "/runs", changed, model.key, 409)
    assert conflict["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    draft = definitions["mcp-draft"]
    changed_graph = copy.deepcopy(draft.graph)
    changed_graph["edges"][0]["points"][0]["y"] += 1
    conflict = api(rt, "POST", "/workflows", {"graph": changed_graph}, draft.key, 409)
    assert conflict["error"]["code"] == "IDEMPOTENCY_CONFLICT"


def verify(rust, java, java_jar=None):
    mock = Mock()
    rt = Runtime(rust, mock)
    try:
        rt.start()
        defs, runs, approval, pending, paused = seed(rt, mock)
        snapshots = baseline(rt, defs, runs, approval, paused)
        invalid = validation_responses(rt)
        schema_version = rt.sql("PRAGMA user_version")
        rt.end()

        # 模拟旧进程刚提交发送意图即退出，目标进程必须能区分“缺回执”和“尚未派发”。
        rt.start(barrier="intent")
        uncertain = submit(rt, "dispatching", model_graph())
        await_value(lambda: (rt.dir / "barrier-reached").exists(), bool)
        rt.end(crash=True)
        posts_before = len(mock.posts)
        if java_jar is not None:
            shutil.copy2(java_jar, rt.dir / "acceptance-service.jar")
        rt.binary = str(Path(java).resolve())
        rt.start()
        crash_result = rt.wait(uncertain.id)
        assert crash_result["error"]["code"] == "MODEL_OUTCOME_UNKNOWN"
        assert len(mock.posts) == posts_before
        assert rt.sql("PRAGMA user_version") == schema_version
        assert rt.sql("PRAGMA integrity_check") == [("ok",)] and rt.sql("PRAGMA foreign_key_check") == []

        for path, original in snapshots.items():
            equal_json(original, api(rt, "GET", path), path)
        initial_counts = counts(rt)
        equal_json(invalid, validation_responses(rt), "图错误回包")
        verify_replay(rt, defs, runs + [approval, paused, uncertain])
        equal_json(initial_counts, counts(rt), "历史回放与重复提交后的行数")
        assert len(mock.posts) == posts_before

        with ThreadPoolExecutor(2) as pool:
            approved = list(pool.map(lambda _: rt.decide(approval.id, pending, "approve"), range(2)))
        assert all(code == 200 for code, _ in approved) and rt.decide(approval.id, pending, "reject")[0] == 409
        assert rt.wait(approval.id)["run"]["status"] == "succeeded"
        assert rt.sql("SELECT COUNT(*) FROM run_events WHERE run_id=? AND kind='approval.resolved'", (approval.id,)) == [(1,)]
        release = f"/runs/{paused.id}/breakpoints/e1/release"
        assert rt.api("POST", release, {})[0] == rt.api("POST", release, {})[0] == 200
        assert rt.wait(paused.id)["run"]["status"] == "succeeded"
        assert rt.sql("SELECT COUNT(*) FROM run_events WHERE run_id=? AND kind='edge.breakpoint_released'", (paused.id,)) == [(1,)]
        assert len(mock.posts) == posts_before
        print(json.dumps({"source": Path(rust).name, "target": Path(java).name, "schemaVersion": schema_version[0][0],
                          "workflowDefinitions": len(defs), "historicalTerminalRuns": len(runs),
                          "matchedGets": len(snapshots), "graphValidationErrors": len(invalid),
                          "resubmittedRuns": len(runs) + 3,
                          "approvalResume": True, "breakpointResume": True, "uncertainCallRedispatches": 0},
                         ensure_ascii=False))
    finally:
        try:
            rt.close()
        finally:
            mock.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rust", type=Path, help="启用了 acceptance-probes 的旧版 Rust 可执行文件")
    parser.add_argument("java", type=Path, nargs="?", help="提供匹配历史版本的 Java 测试启动器")
    parser.add_argument("--java-jar", type=Path, help="与 Rust 使用相同数据库版本的 006 Java 服务 JAR")
    args = parser.parse_args()
    if args.java is None and args.java_jar is None:
        parser.error("请使用 --java-jar 指定历史服务 JAR，或显式传入历史 Java 测试启动器。")
    verify(args.rust, args.java or ROOT / "deploy/java-test-service.sh", args.java_jar)

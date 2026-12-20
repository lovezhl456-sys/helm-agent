"""在隔离运行目录内验收模型配置。所有密钥为夹具，测试启动器禁止发往线上模型。"""
from tests.paths import BROWSER
import argparse
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from tests.support.runtime_support import FIXTURE_KEY, ROOT, Runtime, model_graph


def source():
    return {"default_model": "deepseek/demo", "providers": {"deepseek": {
        "models": ["demo"], "base_url": "https://api.deepseek.com", "json_mode": True,
        "api_key": FIXTURE_KEY + "-file", "proxy_url": None}}}


@contextmanager
def instance():
    rt = Runtime(ROOT / "deploy/java-test-service.sh")
    rt.extra_env.update(HELM_FIXTURES_ONLY="1", MODEL_UI_TEST_LOCAL_MODELS_ONLY="1")
    rt.startup_timeout = 30
    rt.write_config(source())
    try:
        rt.start()
        yield rt
    finally:
        rt.close()


def browser(rt):
    from tests.support.desktop.quality_browser_fixture import Hub, browser_env
    with ThreadingHTTPServer(("127.0.0.1", 0), Hub) as server:
        origin = "http://127.0.0.1:" + str(server.server_port)
        server.meta = dict(origin=origin, fixture="model-settings")
        server.rt = rt
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            subprocess.run(["node", "integrations/browser_model_settings.cjs", origin], cwd=BROWSER,
                           env=browser_env(), check=True, timeout=120)
        finally:
            server.shutdown()
            worker.join(5)


def request(rt, payload=None, status=200):
    method = "GET" if payload is None else "PUT"
    code, body = rt.api(method, "/model-settings", payload)
    assert code == status, (method, code, body.get("error", {}).get("code"))
    assert "api_key" not in json.dumps(body) and "proxy_url" not in json.dumps(body)
    return body


def row(result, provider):
    return next(item for item in result["providers"] if item["provider"] == provider)


def change(current, provider="qwen", **patch):
    data = row(current, provider)
    fields = {k: data[k] for k in ("provider", "models", "streamTools")}
    return {**fields, "revision": current["revision"], **patch}


def local(rt):
    path = rt.dir / "model.json"
    config = source()
    config["extension"] = {"preserve": [1, 2, 3]}
    config["providers"]["deepseek"]["proxy_url"] = "http://user:" + FIXTURE_KEY + "@localhost:1087"
    rt.write_config(config)
    current = request(rt)
    assert current["defaultModel"] == "deepseek/demo"
    assert set(p["provider"] for p in current["providers"]) == {"qwen", "openai", "deepseek"}
    assert row(current, "deepseek")["keySource"] == "file" and not row(current, "deepseek")["streamTools"]
    assert row(current, "qwen")["keySource"] == "none"
    assert all(p["verifyTextTools"] is False for p in current["providers"])
    assert rt.api("GET", "/health")[1]["capabilities"]["modelSettings"]
    payload = change(current, models=["sample", "sample-long"], streamTools=True, verifyTextTools=True,
                     defaultModel="qwen/sample", apiKey=FIXTURE_KEY + "-qwen")
    for origin in (None, "http://other.invalid"):
        headers = {"Content-Type": "application/json"}
        if origin:
            headers["Origin"] = origin
        assert rt.raw("PUT", "/model-settings", json.dumps(payload).encode(), headers)[0] == 403
    assert rt.raw("PUT", "/model-settings", b"{}", {"Content-Type": "text/plain", "Origin": rt.origin})[0] == 415
    duplicate = json.dumps(payload)[:-1] + ',"streamTools":false}'
    assert rt.raw("PUT", "/model-settings", duplicate.encode(),
                  {"Content-Type": "application/json", "Origin": rt.origin})[0] == 400
    for bad in ({"base_url": "https://other.invalid/"}, {"provider": "unknown"}, {"models": ["a", "a"]},
                {"models": ["bad/name"]}, {"models": [".."]}, {"models": ["your-qwen-model"]},
                {"models": ["sk-" + FIXTURE_KEY]}, {"models": [str(x) for x in range(257)]},
                {"streamTools": 1}, {"verifyTextTools": "true"}, {"verifyTextTools": None},
                {"clearKey": True}, {"apiKey": "a\nb"}, {"defaultModel": "qwen/missing"}):
        request(rt, {**payload, **bad}, 400)
    assert json.loads(path.read_text()) == config
    current = request(rt, payload)
    assert row(current, "qwen")["configured"] and row(current, "qwen")["streamTools"]
    assert request(rt, payload, 409)["error"]["code"] == "MODEL_SETTINGS_CONFLICT"
    saved = json.loads(path.read_text())
    assert path.stat().st_mode & 0o777 == 0o600
    assert saved["extension"] == config["extension"]
    assert saved["providers"]["deepseek"] == config["providers"]["deepseek"]
    assert saved["providers"]["qwen"]["base_url"] == "https://dashscope.aliyuncs.com/compatible-mode/v1"
    assert saved["providers"]["qwen"]["stream_tools"]
    assert saved["providers"]["qwen"]["verify_text_tools"] is True
    health = rt.api("GET", "/health")[1]
    assert health["defaultModel"] == "qwen/sample"
    assert {m["id"] for m in health["models"] if m["configured"]} == {
        "deepseek/demo", "qwen/sample", "qwen/sample-long"}
    assert "qwen/sample" in rt.api("GET", "/model-capabilities")[1]["nativeSchema"]
    assert not list(rt.dir.glob(".model-*.tmp"))
    request(rt, change(current, models=[]), 400)
    current = request(rt, change(current, streamTools=False, apiKey=""))
    assert row(current, "qwen")["configured"] and not row(current, "qwen")["streamTools"]
    assert row(current, "qwen")["verifyTextTools"] is True and not row(current, "deepseek")["verifyTextTools"]
    current = request(rt, change(current, verifyTextTools=False))
    assert row(current, "qwen")["verifyTextTools"] is False
    assert json.loads(path.read_text())["providers"]["qwen"]["api_key"] == FIXTURE_KEY + "-qwen"
    # 两个页面只更换密钥，较晚的更新也必须检出冲突。
    with ThreadPoolExecutor(2) as pool:
        statuses = list(pool.map(lambda i: rt.api("PUT", "/model-settings",
                                change(current, apiKey=FIXTURE_KEY + "-new-" + str(i)))[0], [1, 2]))
    assert sorted(statuses) == [200, 409]
    current = request(rt, change(request(rt), models=[], clearKey=True, defaultModel="deepseek/demo"))
    assert not row(current, "qwen")["configured"] and not row(current, "qwen")["models"]
    current = request(rt, change(current, "openai", models=["sample"], apiKey=FIXTURE_KEY))
    rt.end()
    rt.start()
    assert request(rt)["providers"] == current["providers"]
    assert request(rt, change(current), 409)["error"]["code"] == "MODEL_SETTINGS_CONFLICT"


def frozen_settings(rt):
    # 先到人工审批，再打开额外的模型确认。已提交的旧运行不能在恢复时静默增加费用。
    req = model_graph("deepseek", "demo")
    graph = req["graph"]
    graph["nodes"].insert(1, dict(id="h", type="human", name="审批", x=100, y=0))
    graph["edges"][0]["to"] = "h"
    graph["edges"].append({"id": "eh", "from": "h", "port": "next", "to": "p"})
    run = rt.create(req)
    approval = rt.wait(run, {"waiting_approval"})["pendingApproval"]["approvalId"]
    current = request(rt, change(request(rt), "deepseek", verifyTextTools=True))
    assert row(current, "deepseek")["verifyTextTools"] is True
    assert rt.decide(run, approval, "approve")[0] == 200
    assert rt.wait(run)["error"]["code"] == "MODEL_CONFIG_CHANGED"


def file_guards(rt):
    path = rt.dir / "model.json"
    path.unlink()
    template = request(rt)
    assert not template["defaultModel"] and all(not p["models"] for p in template["providers"])
    assert rt.api("GET", "/health")[1]["models"] == []
    current = request(rt, change(template, models=["first"]))
    assert current["defaultModel"] == "qwen/first"
    assert not request(rt, change(current, models=[]))["defaultModel"]
    path.chmod(0o400)
    assert request(rt)["readOnlyReason"]
    request(rt, change(request(rt)), 403)
    path.chmod(0o644)
    request(rt, status=400)
    path.unlink()
    private = rt.dir / "protected.json"
    private.write_text(json.dumps(source()))
    private.chmod(0o600)
    path.symlink_to(private)
    request(rt, status=400)
    path.unlink()
    profile = source()
    profile["providers"]["deepseek"]["base_url"] = "https://api.deepseek.com.other.invalid"
    rt.write_config(profile)
    assert row(request(rt), "deepseek")["readOnlyReason"]
    request(rt, change(request(rt), "deepseek", apiKey=FIXTURE_KEY), 403)
    profile["providers"]["qwen"] = {"models": ["demo"], "base_url":
        "https://sample.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"}
    rt.write_config(profile)
    assert row(request(rt), "qwen")["readOnlyReason"] is None
    request(rt, change(request(rt), streamTools=True))
    assert json.loads(path.read_text())["providers"]["qwen"]["base_url"] == profile["providers"]["qwen"]["base_url"]
    rt.write_config({"base_url": "https://api.deepseek.com", "model": "demo", "api_key": FIXTURE_KEY})
    assert request(rt)["readOnlyReason"]
    request(rt, change(request(rt)), 403)


def mounted(rt):
    rt.end()
    path = rt.dir / "model.json"
    path.unlink()
    mount = rt.dir / "initial.json"
    mount.write_text(json.dumps(source()))
    mount.chmod(0o400)
    old = mount.read_bytes()
    rt.extra_env.update(MODEL_UI_MODEL_FILE=str(mount), MODEL_UI_QWEN_API_KEY=FIXTURE_KEY+"-env")
    rt.start()
    original = request(rt)
    assert original["readOnlyReason"]
    request(rt, change(original), 403)
    assert not path.exists()
    rt.end()
    rt.extra_env.update(MODEL_UI_EDITABLE_MODELS="1")
    rt.start()
    current = request(rt)
    assert not current["readOnlyReason"] and not path.exists()
    assert row(current, "qwen")["keySource"] == "environment"
    request(rt, change(current, clearKey=True), 400)
    request(rt, change(current, apiKey=FIXTURE_KEY), 400)
    assert not path.exists()
    saved = request(rt, change(current, models=["demo"], streamTools=True, defaultModel="qwen/demo"))
    assert saved["defaultModel"] == "qwen/demo" and mount.read_bytes() == old
    assert FIXTURE_KEY+"-env" not in path.read_text() and path.stat().st_mode & 0o777 == 0o600
    assert json.loads(path.read_text())["providers"]["deepseek"] == source()["providers"]["deepseek"]
    rt.end()
    del rt.extra_env["MODEL_UI_QWEN_API_KEY"]
    rt.start()
    assert request(rt)["defaultModel"] == "qwen/demo" and not row(request(rt), "qwen")["configured"]
    path.write_text("{")
    request(rt, status=400)
    assert rt.api("GET", "/health")[1]["modelConfigError"] and mount.read_bytes() == old


def permissions(rt):
    from tests.support.team import Member, enable
    owner = Member(rt, enable(rt))
    def member(actions, models):
        grant = dict(name="模型配置验收", actions=actions, resources={"models": models}, active=True)
        return Member(rt, owner.call("POST", "/team/members", grant, 201)["accessKey"])
    admin = member(["view", "manage"], ["*"])
    assert admin.call("GET", "/health")["capabilities"]["modelSettings"]
    patch = change(admin.call("GET", "/model-settings"), models=["demo"], apiKey=FIXTURE_KEY)
    for who in (owner, member(["view", "edit"], ["*"]), member(["view", "manage"], ["deepseek/demo"])):
        assert not who.call("GET", "/health")["capabilities"]["modelSettings"]
        who.call("GET", "/model-settings", status=403)
        who.call("PUT", "/model-settings", patch, status=403)
    Member(rt).call("GET", "/model-settings", status=401)
    reply = admin.call("PUT", "/model-settings", patch)
    assert row(reply, "qwen")["configured"] and FIXTURE_KEY not in json.dumps(reply)
    before = (rt.dir / "model.json").read_bytes()
    user = admin.principal
    owner.call("PUT", "/team/members/" + user["id"],
               dict(name=user["name"], actions=["view"], resources={"models": ["*"]},
                    revision=user["revision"], active=True))
    admin.call("PUT", "/model-settings", change(reply, clearKey=True), status=401)
    assert (rt.dir / "model.json").read_bytes() == before


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser", action="store_true", help="单独运行桌面联调")
    args = parser.parse_args()
    if args.browser:
        with instance() as runtime:
            browser(runtime)
        from tests.suites.integrations.tool_dispatch.desktop import run as verify_dispatch
        verify_dispatch()
    else:
        with instance() as runtime:
            local(runtime)
            frozen_settings(runtime)
            file_guards(runtime)
            mounted(runtime)
        with instance() as runtime:
            permissions(runtime)
        print("模型目录验收通过。三家配置、并发修订、密钥保护、私有副本、重启及团队权限均已核对。")

"""验收启动器只允许绑定的模型替身。外部地址使用无效域名，反例无真实凭据。"""
from contextlib import closing
from copy import deepcopy
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch
import json
import os
import sys

from tests.support.authoring_fixture import AuthoringFixture
from tests.support.runtime_support import ROOT, Mock, Runtime, model_graph
from tests.suites.quality.provenance.quality_provider_evidence import live


def check_mcp_connection():
    """直接检查空通知的连接约定，不依赖线程调度或固定等待时间。"""
    with closing(AuthoringFixture()) as tool:
        headers = {"Authorization": "Bearer test-mcp-credential", "Content-Type": "application/json"}

        def post(payload, expected_status):
            with closing(HTTPConnection(*tool.server.server_address, timeout=5)) as client:
                client.request("POST", "/mcp", json.dumps(payload), headers)
                with client.getresponse() as response:
                    assert response.status == expected_status
                    assert response.getheader("Connection", "").lower() == "close", payload["method"]
                    return response.headers, response.read()

        init, body = post({"jsonrpc": "2.0", "id": 1, "method": "initialize"}, 200)
        headers["Mcp-Session-Id"] = init["Mcp-Session-Id"]
        headers["MCP-Protocol-Version"] = json.loads(body)["result"]["protocolVersion"]
        _, body = post({"jsonrpc": "2.0", "method": "notifications/initialized"}, 202)
        assert body == b"" and not tool.calls


def run():
    check_mcp_connection()
    with patch.dict(os.environ, {"HELM_FIXTURES_ONLY":"1"}):
        try:
            live(Path("/never-open-this-file"), "deepseek/deepseek-flash")
        except ValueError as error:
            assert "不读取" in str(error)
        else:
            raise AssertionError("自动化入口不得打开真实模型文件")
    allowed, other = Mock(), Mock()
    rt = Runtime(ROOT/"deploy/java-test-service.sh",allowed)
    try:
        config=json.loads((rt.dir/"model.json").read_text())
        with patch.dict(os.environ, {"MODEL_UI_TEST_MANUAL_PROVIDER":"explicit-live",
                                     "MODEL_UI_TEST_MODEL_ORIGIN":other.url, "HELM_FIXTURES_ONLY":"1"}):
            rt.start()
        # 管理端允许查看离线状态。该读取不能把隔离失败变成可以执行。
        status, details = rt.api("GET", "/functions/runtime?describe=true")
        assert status == 200 and isinstance(details["available"], bool)
        status, probe = rt.api("GET", "/functions/runtime")
        if sys.platform == "linux" and not details["available"]:
            assert status == 503 and probe["error"]["code"] == "FUNCTION_RUNTIME_UNAVAILABLE"
        else:
            assert status == 200 and probe == details
        if not details["available"]:
            schema = {"type":"object", "properties":{}}
            draft = {"name":"未就绪测试", "code":"def main(inputs): return {}",
                     "inputSchema":schema, "outputSchema":schema}
            status, result = rt.api("POST", "/functions/test", {"draft":draft, "input":{}})
            assert status == 503 and result["error"]["code"] == "FUNCTION_RUNTIME_UNAVAILABLE"
        # 即使误填了密钥，未替换公开模板中的模型名称也不应把请求发出去。
        template=json.loads((ROOT/"deploy/model.example.json").read_text())
        for key,provider in template["providers"].items():
            assert provider["api_key"]=="" and provider["proxy_url"] is None
            assert provider["models"]==["your-"+key+"-model"]
            provider["api_key"]=config["providers"][key]["api_key"]
            provider["base_url"]=allowed.url+"/"+key
        rt.write_config(template)
        health=rt.api("GET","/health")[1]
        assert not health["modelConfigured"] and not health["modelConfigError"]
        for key,provider in template["providers"].items():
            terminal=rt.wait(rt.create(model_graph(key,provider["models"][0])))
            assert terminal["error"]["code"]=="MODEL_NOT_CONFIGURED"
        assert not allowed.posts and not other.posts
        def check(profile, accepted):
            rt.write_config(profile)
            request=model_graph()
            terminal=rt.wait(rt.create(request))
            assert terminal["run"]["status"]==("succeeded" if accepted else "failed")
            if not accepted:
                assert terminal["error"]["code"]=="TEST_MODEL_BLOCKED",terminal["error"].get("code")
            assert not other.posts, "未登记的接收器不应收到请求"
        check(config,True)
        for field,value in (("base_url",other.url+"/other"),("proxy_url",other.url),
                            ("base_url","https://unconfigured-model.invalid/v1")):
            bad=deepcopy(config)
            bad["providers"]["openai"][field]=value
            check(bad,False)
        assert len(allowed.posts)==1
        check(config,True)
        assert len(allowed.posts)==2
        print("模型隔离通过。登记替身收到两次请求，未登记端口、未登记代理及外部地址均在派发前阻断。")
    finally:
        rt.close()
        other.close()
        allowed.close()


if __name__=="__main__":
    run()

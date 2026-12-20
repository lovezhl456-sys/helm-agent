"""日常验收入口的隔离场景与回归。直接执行本文件只运行命令行自身测试。"""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tests.paths import HELM
from tests.support.identity import uid
from tests.support.scripts import load_script

verify = load_script(HELM / "deploy/verify.py")


def quick():
    """一个 JVM、一个临时 SQLite、回环签名请求和真实 HTTP 接收器。"""
    from tests.support.execution.approvals import (
        api_body,
        approved,
        branch_graph,
        pending,
        register,
        save,
        start,
        workflow,
    )
    from tests.support.quality.quality_support import Lab
    with Lab(seed=False) as lab:
        assert lab.rt.port not in (8080, 18080) and not getattr(lab.rt, "mydb", None)
        target = save(lab, "/http-apis", api_body(lab))["id"]
        register(lab, {"fixture": workflow(lab, *branch_graph(target, "session"))})
        rid = start(lab)
        preview = pending(lab, rid)
        assert not lab.model.writes
        result = approved(lab, rid, preview, "B2048")
        assert lab.model.posts and result["request"]["outputs"][0]["text"] == lab.model.reply
        for key in ("session", "message"):
            status, body = lab.rt.api("POST", "/http-apis", api_body(lab, "GET", key), uid())
            assert status == 400 and body["error"]["path"] == "outputs[0].name"
        assert save(lab, "/http-apis", api_body(lab, "GET"))["outputScope"] == "apiResult"
        for unit, invalid in (("request", False), ("operation", True)):
            rule = dict(metricId="errorRate", sampleUnit=unit, absoluteLimit=30)
            body = dict(routingMode="upstream", upstreamCapabilities={"unitId": True},
                        stages=[dict(targetBps=100, metrics=[rule])])
            errors = lab.call("POST", f"/agents/{lab.agent}/stage-checks", body)["errors"]
            assert bool(errors) == invalid
        check_decisions(lab)


def check_decisions(lab):
    """同一临时服务内再建纯问答 Agent，测待复核、冲突评分和拒绝放量。"""
    from tests.support.quality.standards import publish, policy, end
    from tests.support.quality.repairs import until
    from tests.support.release.versions import draft, set_agent, experiment
    from tests.support.release.draft import envelope
    lab.agent = lab.new_agent()
    lab.release = lab.register(lab.agent)
    publish(lab)
    policy(lab, gates=[dict(itemId="refund",mode="must")],
           inspection=dict(sampleBps=10000,idleSec=600,riskKeywords=[]),
           riskRules=[dict(itemId="refund",evidenceType="model",action="rollback")])
    turn=lab.turn("查询退款进度")
    rid=turn["runId"]
    assert lab.wait(rid)["request"]["status"]=="succeeded"
    lab.model.answers["会话深检"]=dict(findings=[dict(runId=rid,itemId="refund",status="fail",
            reason="没有可核对的位置",evidence=False)])
    closed=lab.call("POST",end(lab,turn),dict(eventId=uid(),lastTurnId=turn["turnId"]),source=True)
    audit=until(lab,"/inspections/"+closed["inspectionId"],{"completed"})
    issue,=audit["findings"]
    assert issue["status"]=="unknown" and issue["action"]=="review" and not audit["repairIds"]
    set_agent(lab,persona="退款助手，先核对申请编号。")
    prefix="/agents/"+lab.agent
    body=dict(envelope(draft(lab)),reason="隔离验收",baseReleaseId=lab.release)
    candidate=lab.call("POST",prefix+"/draft-candidates",body,201)
    lab.model.answers["回归评测"]=dict(scores=[dict(itemId="refund",status=status,reason="冲突对照")
                                                   for status in ("fail","pass")])
    created=lab.call("POST",prefix+"/replays",dict(candidateId=candidate["candidateId"],
            baselineReleaseId=lab.release,cases=[dict(runId=rid)]))
    batch=until(lab,"/replays/"+created["batchId"],{"completed"})
    gate=lab.call("GET","/gates/"+batch["gateId"])
    assert gate["decision"]=="blocked" and gate["checks"][0]["unknown"]==1
    assert experiment(lab,candidate,gate,409)["error"]["code"]=="GATE_BLOCKED"
    assert draft(lab)["stableReleaseId"]==lab.release


def probe(name):
    # 部分已有专项只提供组合入口。这里复用相同用例和断言，避免修订时出现两份验收逻辑。
    if name == "quick":
        quick()
    elif name in ("dependencies", "draft"):
        from tests.suites.operations.phase1_draft import dependencies, draft
        (dependencies if name == "dependencies" else draft)()
    elif name in ("queues", "retention"):
        from tests.suites.operations.phase1_operations import queues, fair, retention
        if name == "queues":
            queues()
            fair()
        else:
            retention(False)
    elif name in ("identifiers", "bytes", "semantic"):
        from tests.support.catalog.encoder import service
        from tests.suites.operations.phase1_resources import identifiers, byte_cases, semantic
        from tests.support.quality.quality_support import Lab
        with service() if name == "semantic" else Lab(seed=False) as lab:
            {"identifiers": identifiers, "bytes": byte_cases, "semantic": semantic}[name](lab)
    else:
        raise SystemExit(2)


class VerifyCLI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.capture = io.StringIO()
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(contextlib.redirect_stdout(self.capture))
        self.stack.enter_context(contextlib.redirect_stderr(self.capture))
        self.stack.enter_context(patch.object(verify, "REPORT", self.folder))

    def call(self, *args, outcomes=None):
        executed = []
        def mock_run(check, env):
            self.assertEqual(env["HELM_FIXTURES_ONLY"], "1")
            executed.append(check.key)
            return (outcomes or {}).get(check.key, ("passed", ""))
        with patch.object(verify, "capture", return_value='openjdk version "21.0.4"'), \
             patch.object(verify, "fingerprint", return_value="a"*64), \
             patch.object(verify, "build", return_value="a"*64), \
             patch.object(verify, "run", side_effect=mock_run):
            result = verify.main(args)
        return result, executed

    def test_sample_scripts_are_scoped(self):
        from tests.support.mobility import load_examples

        sentinel = object()
        before = list(sys.path)
        with patch.dict(sys.modules, {"turns": sentinel, "confirmation": sentinel, "configure": sentinel}):
            configure, turns, scenarios = load_examples()
            self.assertIs(configure.turns, turns)
            self.assertEqual(set(configure.SCENARIOS), set(scenarios))
            for name in ("turns", "confirmation", "configure"):
                self.assertIs(sys.modules[name], sentinel)
            self.assertEqual(before, sys.path)

    def test_catalog_and_selection(self):
        items = list(verify.catalog())
        by_name = {item.key: item for item in items}
        self.assertEqual(len(items), len(by_name))
        self.assertEqual(list(verify.CASES), [f"R{n:02d}" for n in range(1, 18)])
        for case in verify.CASES:
            checks = verify.selection("quick", {case}, by_name)
            self.assertEqual(checks[0].key, case)
            self.assertTrue(all(c.cases == (case,) for c in checks))
            self.assertTrue(verify.selection("full", {case}, by_name))
        self.assertTrue(all((verify.BACKEND / c.source).is_file() for c in items))
        self.assertIn("openssl", by_name["ci.implementation.runtime_acceptance"].needs)
        for job in ("implementation", "mysql"):
            self.assertEqual(by_name[f"ci.{job}.tool_execution"].source, "tests/suites/integrations/tool_execution.py")
        self.assertIn("mysql", by_name["ci.mysql.tool_execution"].needs)
        self.assertIn("browser", by_name["ci.product.model_settings"].needs)
        self.assertIn("browser", by_name["ci.phase1.browser_fixture_scope_test"].needs)
        for suffix in ("versions", "lifecycle", "desktop"):
            self.assertIn("mysql", by_name["ci.versions.phase2_"+suffix].needs)
        self.assertIn("browser", by_name["ci.versions.phase2_desktop"].needs)
        for suite in ("product_directory", "product_canvas", "agent_editor_recovery", "product_actions",
                      "product_canvas_continuity", "product_desktop", "product_forms", "product_governance"):
            needs = by_name["ci.product."+suite].needs
            self.assertIn("browser", needs)
            self.assertEqual("mysql" in needs, suite in ("agent_editor_recovery", "product_actions", "product_governance"))
        with patch.object(verify.subprocess, "run", side_effect=AssertionError):
            self.assertEqual(verify.main(["list"]), 0)
        self.assertIn("R17", self.capture.getvalue())
        self.assertFalse(any(self.folder.iterdir()))
        self.assertEqual(self.call("quick"), (0, ["quick"]))
        self.assertEqual(self.call("quick", "--case", "r10", "--case", "R10"), (0, ["R10"]))

    def test_focus_on_existing_jobs_and_checks(self):
        chosen="ci.phase1.quality_aftercare_matrix"
        with patch.object(verify.subprocess, "run", side_effect=AssertionError):
            self.assertEqual(verify.main(["list","--job","phase1"]),0)
        self.assertIn(chosen,self.capture.getvalue())
        self.assertNotIn("ci.versions.",self.capture.getvalue())
        with patch.object(verify, "available", return_value=True):
            self.assertEqual(self.call("full","--job","versions"),(0,[
                "ci.versions.phase2_versions","ci.versions.phase2_lifecycle","ci.versions.phase2_desktop"]))
            self.assertEqual(self.call("full","--check",chosen,"--check",chosen),(0,[chosen]))
            failure={chosen:("failed","退出码 1")}
            self.assertEqual(self.call("full","--check",chosen,outcomes=failure),(1,[chosen]))
            self.assertEqual(self.call("failed","--job","versions"),(2,[]))
            self.assertEqual(self.call("failed","--check",chosen),(0,[chosen]))
        for args in (("full","--check","ci.unknown"),("full","--check","../deploy/release.py"),
                     ("quick","--job","native"),("full","--case","R03","--job","versions")):
            with self.assertRaises(SystemExit):
                self.call(*args)

    def test_aftercare_summary_from_fixture_counts_only(self):
        data=dict(channel="fixture", orders=12, turnRetries=24, orderReads=12, fixtureModelCalls=22,
                  matchedModelReceipts=22, realModelCalls=0, private="HIDDEN")
        status, note=verify.aftercare_note(b"HIDDEN\n"+json.dumps(data).encode())
        self.assertEqual(status,"passed")
        self.assertIn("回执匹配 22 次",note)
        self.assertNotIn("HIDDEN",note)
        for patch_data in (dict(channel="other"),dict(orderReads=13),dict(matchedModelReceipts=0),
                           dict(realModelCalls=1),dict(realModelCalls=False),dict(orders="HIDDEN")):
            self.assertEqual(verify.aftercare_note(json.dumps({**data,**patch_data}).encode())[0],"failed")
        self.assertEqual(verify.aftercare_note(b"")[0],"failed")

    def test_cached_mysql(self):
        env={"HELM_TEST_MYSQL_IMAGE":"mysql:8.4"}
        with patch.dict(os.environ,{},clear=True):
            with patch.object(verify,"capture",side_effect=["unix:///tmp/local","", "sha256:cafe"]):
                self.assertTrue(verify.available("mysql",env))
                self.assertEqual(env["HELM_TEST_MYSQL_IMAGE"],"mirror.gcr.io/library/mysql:8.4")
            with patch.object(verify,"capture",side_effect=["tcp://remote"]):
                self.assertFalse(verify.available("mysql",env))

    def test_failed_only_uses_known_ids(self):
        self.assertEqual(self.call("quick", "--case", "R10", "--case", "R14",
                                   outcomes={"R10": ("failed", "退出码 1")})[0], 1)
        path = self.folder/"latest.json"
        data = json.loads(path.read_text())
        data["checks"][0]["command"] = ["publish"]
        data["checks"][0]["source"] = "not-a-test"
        path.write_text(json.dumps(data))
        self.assertEqual(self.call("failed"), (0, ["R10"]))
        self.assertEqual(self.call("failed"), (0, []))
        self.assertNotIn("publish", path.read_text())
        for key in ("../deploy/switch.py", "quick;deploy", None):
            data["checks"][0]["id"] = key
            path.write_text(json.dumps(data))
            with self.assertRaises(SystemExit):
                self.call("failed")

    def test_redacted_results(self):
        private = "PRIVATE-EXAMPLE-FIXTURE"
        fake = subprocess.CompletedProcess([], 1, stdout=(f'File "/{private}/tests/suites/operations/phase1_quality.py", line 11\n'
                f'AssertionError: {private}').encode())
        env = {"OPENAI_API_KEY": private, "MODEL_UI_DATA_DIR": private, "PYTHONPATH": private,
               "MODEL_UI_TEST_MANUAL_PROVIDER": "explicit-live", "HELM_RELEASE": private}
        with patch.dict(os.environ, env), patch.object(verify.subprocess, "run", return_value=fake):
            clean = verify.env_for_tests()
            self.assertNotIn(private, json.dumps(clean))
            self.assertNotIn("MODEL_UI_TEST_MANUAL_PROVIDER", clean)
            status, note = verify.run(next(verify.catalog()), clean)
        self.assertEqual(status, "failed")
        self.assertIn("phase1_quality.py", note)
        self.call("quick", outcomes={"quick": (status, note)})
        for path in self.folder.glob("latest.*"):
            self.assertNotIn(private, path.read_text())
        self.assertNotIn(private, self.capture.getvalue())

    def test_browser_error_keeps_only_repository_locations(self):
        private = "PRIVATE-BROWSER-DETAIL"
        output = (f"Error: {private}\n"
                  f"    at fake (/{private}/tests/not_in_helm.cjs:20:6)\n"
                  f"    at runner (/{private}/tests/../other.cjs:123:9)\n"
                  f"    at checkDesktop (/{private}/tests/browser/operations/browser_phase1_resources.cjs:37:5)\n"
                  f'  File "/{private}/tests/suites/operations/phase1_resources.py", line 281\n').encode()
        with patch.object(verify.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, stdout=output)):
            result, detail = verify.run(next(verify.catalog()), {})
        self.assertEqual(result, "failed")
        self.assertEqual(detail, "退出码 1，tests/browser/operations/browser_phase1_resources.cjs 第 37 行，tests/suites/operations/phase1_resources.py 第 281 行")

    def test_missing_requirements_and_partial_retry(self):
        with patch.object(verify, "available", return_value=False), patch.object(verify.platform, "system", return_value="Linux"):
            code, ran = self.call("full", "--case", "R10")
        self.assertEqual((code, ran), (2, []))
        states = {i["status"] for i in json.loads((self.folder/"latest.json").read_text())["checks"]}
        self.assertEqual(states, {"missing", "unsupported"})
        self.assertEqual(self.call("failed"), (2, []))
        failures = {"R10": ("failed", "退出码 1"), "R14": ("failed", "退出码 1")}
        self.call("quick", "--case", "R10", "--case", "R14", outcomes=failures)
        self.assertEqual(self.call("failed", "--case", "R14"), (1, ["R14"]))
        self.assertEqual(self.call("failed"), (0, ["R10"]))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--probe":
        probe(sys.argv[2])
    else:
        unittest.main()

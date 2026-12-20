"""010 AC-042：独立身份经真实 HTTP 执行权限矩阵。仅使用临时数据库和回环模型。"""
import argparse
import base64
from contextlib import nullcontext
from urllib.parse import urlencode

from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.standards import end
from tests.support.quality.repairs import CHANGES
from tests.support.quality.experiments import approve, create
from tests.support.runtime_support import await_value
from tests.support.team import Member, enable


def contains(value, key):
    if isinstance(value, dict):
        return key in value or any(contains(v, key) for v in value.values())
    return isinstance(value, list) and any(contains(item, key) for item in value)


def wait(member, url, desired="completed"):
    def ready(result):
        assert result["status"] not in ("failed", "cancelled", "rejected"), (url, result.get("error"))
        return result["status"] == desired
    return await_value(lambda: member.call("GET", url), ready, timeout=35)


class Matrix:
    def __init__(self, lab):
        self.lab = lab
        self.denied = 0
        rt = lab.rt
        status, library = rt.api("POST", "/knowledge-bases", dict(name="矩阵时限表"))
        assert status == 201
        self.lib = library["id"]
        self.kb = "/knowledge-bases/" + self.lib
        record = "检索词,时限,业务\n退款,7 天到账,售后\n"
        status, _ = rt.api("POST", self.kb + "/import", dict(
            revision=library["revision"], filename="rules.csv", tags=["退款"],
            data=base64.b64encode(record.encode()).decode(),
            mapping={"search":["检索词"], "display":["时限"], "metadata":["业务"]}))
        assert status == 200
        self.a = lab.new_agent(dict(name="售后测试甲"))
        self.k = lab.new_agent(dict(name="知识测试乙", libraries=[self.lib], contentTags=["退款"]))
        self.unrelated = lab.new_agent(dict(name="范围外丙"))
        # 在同一隔离库内留下丙的历史审批和实际曝光行，防止空表错误地证明范围隔离。
        lab.agent = self.unrelated
        lab.release = lab.register(lab.agent)
        self.other_exp, other = create(lab, "user_hash", [{"targetBps":100}])
        self.other_approval = approve(lab, self.other_exp)["approvalId"]
        self.other_run = lab.turn("第三方历史验收", userId=uid())["runId"]
        assert lab.wait(self.other_run)["request"]["status"] == "succeeded"
        prior = "/experiments/" + self.other_exp
        exp = lab.call("GET", prior)
        assert exp["exposureTotal"] == 1 and exp["exposures"][0]["id"] == self.other_run
        stopped = lab.call("POST", prior + "/stop", dict(expectedRevision=exp["revision"], reason="仅保留跨对象对照"))
        assert stopped["activeBps"] == 0
        self.foreign = (self.unrelated, self.other_exp, self.other_approval, self.other_run,
                        other["candidateId"], other["gateId"], other["batchId"])
        status, health = rt.api("GET", "/health")
        assert status == 200 and health.get("defaultModel")
        self.manager = Member(rt, enable(rt))

        def grant(name, rights, agents=None, knowledge=True, model=True):
            scope = {"agents": agents if agents is not None else [self.a, self.k]}
            if model:
                scope["models"] = [health["defaultModel"]]
            if knowledge:
                scope["knowledge"] = [self.lib]
            record = self.manager.call("POST", "/team/members", dict(name=name, active=True,
                actions=["view", *rights.split()], resources=scope), 201)
            return Member(rt, record["accessKey"])

        self.viewer = grant("观察员", "")
        self.editor = grant("编排员", "edit debug apply")
        self.inspector = grant("质检员", "review evidence")
        self.publisher = grant("发布审核员", "register approve publishKnowledge")
        self.responder = grant("应急负责人", "withdraw stop")
        self.no_library = grant("缺库权限的审核员", "register approve publishKnowledge", knowledge=False)
        self.no_model = grant("缺模型权限的审核员", "register", model=False)
        self.outside = grant("同库异范围", "edit debug review evidence register publishKnowledge approve stop", [self.unrelated])

    def deny(self, members, method, path, body=None):
        for member in members:
            result = member.call(method, path, body, 403)
            assert set(result) == {"error"} and result["error"]["code"] == "TEAM_DENIED", path
            self.denied += 1

    def revoke_evidence(self, run):
        # 同一名质检员只撤销证据权限。原标签页失效，重新登录仍能看到脱敏请求。
        member = dict(name="仅撤证据权限", active=True, actions=["view", "review", "evidence"],
                      resources={"agents":[self.a]})
        invitation = self.manager.call("POST", "/team/members", member, 201)
        old = Member(self.lab.rt, invitation["accessKey"])
        target = "/quality/requests/" + run
        assert contains(old.call("GET", target), "modelRequest")
        change = dict(member, revision=invitation["revision"], actions=["view", "review"])
        self.manager.call("PUT", "/team/members/" + invitation["id"], change)
        old.call("GET", target, status=401)
        fresh = Member(self.lab.rt, invitation["accessKey"])
        current = fresh.call("GET", target)
        assert current["request"]["runId"] == run and not contains(current, "modelRequest")

    def audit(self, member, action):
        rows = self.manager.call("GET", "/team/audit?memberId=" + member.principal["id"])["items"]
        assert any(r["action"] == action and r["result"] in (200, 201, 202) for r in rows), action

    def check_approval_scope(self, path, approval):
        # 验证真实可见的历史，随后复用同一个 URL 和游标切换质检员。
        forbidden = "/quality/experiments/" + self.other_exp
        source = self.outside.call("GET", forbidden)
        assert source["exposureTotal"] == 1 and source["exposures"][0]["id"] == self.other_run
        assert source["approvals"][0]["approvalId"] == self.other_approval
        for route in (forbidden, forbidden + "?beforeExposureId=" + self.other_run,
                      forbidden + "?agentId=" + self.a,
                      "/quality/approvals?agentId=" + self.unrelated,
                      "/quality/experiments?agentId=" + self.unrelated,
                      "/team/approvals/" + self.other_approval + "/reviewers",
                      "/quality/requests/" + self.other_run, "/request-logs/" + self.other_run):
            self.deny([self.inspector], "GET", route)
        visible = self.inspector.call("GET", path)
        assert visible["pendingApproval"]["approvalId"] == approval
        assert visible["exposureTotal"] == 0 and not visible["exposures"]
        assert not visible["reviewers"]["canDecide"]
        for result in (visible, self.inspector.call("GET", "/quality/approvals?agentId=" + self.a),
                       self.inspector.call("GET", "/quality/experiments?agentId=" + self.a),
                       self.inspector.call("GET", "/team/approvals/" + approval + "/reviewers"),
                       self.inspector.call("GET", "/team/tasks")):
            assert not any(value in str(result) for value in self.foreign)
        print("已验证本申请可查、他人历史曝光及审批直达和分页均不可查。")

    def edit_and_debug(self):
        path = "/agents/" + self.a
        assert {r["id"] for r in self.viewer.call("GET", "/agents")["items"]} == {self.a, self.k}
        self.deny([self.manager, self.outside], "GET", path)
        self.deny([self.editor, self.inspector, self.publisher, self.viewer, self.responder], "GET", "/team/members")
        self.deny([self.editor, self.publisher], "POST", "/team/members",
                  dict(name="不得越权邀请", active=True, actions=["view"], resources={"agents":[self.a]}))
        assert all(row["name"] != "不得越权邀请" for row in self.manager.call("GET", "/team/members")["items"])
        old = self.viewer.call("GET", path)
        body = dict(revision=old["revision"], config=dict(old["config"], opening="矩阵验收开场白"))
        self.deny([self.manager, self.viewer, self.inspector, self.publisher, self.outside], "PUT", path, body)
        assert self.viewer.call("GET", path)["revision"] == old["revision"]
        edited = self.editor.call("PUT", path, body)
        assert edited["revision"] == old["revision"] + 1
        assert self.viewer.call("GET", path)["config"]["opening"] == body["config"]["opening"]
        sid = uid()
        sessions = path + "/sessions"
        self.deny([self.viewer, self.publisher, self.inspector, self.outside], "POST", sessions, dict(id=sid))
        session = sessions + "/" + sid
        assert self.editor.call("POST", sessions, dict(id=sid), 201)["id"] == sid
        marker = "SYNTH-" + uid()
        question = dict(id=uid(), message="退款 api_key=" + marker)
        self.deny([self.viewer, self.inspector, self.outside], "POST", session + "/turns", question)
        run = self.editor.call("POST", session + "/turns", question)["runId"]
        status = await_value(lambda: self.editor.call("GET", "/runs/" + run),
                             lambda r:r["run"]["status"] in ("succeeded", "failed"), timeout=30)
        assert status["run"]["status"] == "succeeded"
        for endpoint in (session, "/runs/" + run + "/timeline"):
            self.deny([self.manager, self.outside], "GET", endpoint)
            limited = self.viewer.call("GET", endpoint)
            full = self.inspector.call("GET", endpoint)
            assert contains(full, "sessionWrites") and not contains(limited, "sessionWrites")
            assert marker not in str(full) and marker not in str(limited)
        for endpoint in ("/request-logs/" + run, "/runs/" + run):
            self.deny([self.manager, self.outside], "GET", endpoint)
            for member in (self.viewer, self.inspector):
                result = str(member.call("GET", endpoint))
                assert "[隐藏]" in result and marker not in result
        assert not self.viewer.call("GET", "/request-logs?" + urlencode({"q":marker}))["items"]
        print("已验证编辑、调试、会话与请求脱敏、受限字段及跨 Agent 直达。")

    def setup_release(self, agent):
        lab = self.lab
        lab.agent = agent
        url = "/quality/agents/" + agent
        summary = self.publisher.call("GET", url + "/releases")
        body = {k:summary[k] for k in ("agentRevision", "workflowRevision", "dependencyDigest")}
        body["reason"] = "临时工作区登记基线"
        self.deny([self.no_model], "GET", url + "/releases")
        denied = [self.viewer, self.manager, self.editor, self.inspector, self.outside, self.no_model]
        if agent == self.k:
            denied.append(self.no_library)
        self.deny(denied, "POST", url + "/releases", body)
        lab.release = self.publisher.call("POST", url + "/releases", body, 201)["releaseId"]
        assert lab.release in str(self.inspector.call("GET", url + "/releases"))
        self.audit(self.publisher, "register")
        draft = dict(generationMode="manual", items=[dict(itemId="refund", title="退款时效",
            condition="询问到账", judge="核实退款时间", evidence=["订单记录"])])
        endpoint = url + "/standards/drafts"
        self.deny([self.editor, self.publisher, self.outside], "POST", endpoint, draft)
        saved = self.inspector.call("POST", endpoint, draft)
        self.inspector.call("POST", endpoint + "/" + saved["draftId"] + "/decisions",
                            dict(decision="approve", expectedRevision=saved["revision"]))
        policy = self.inspector.call("GET", url + "/policy")
        sections = dict(repairMode="auto", inspection={"idleSec":900, "sampleBps":10000},
                        gates=[dict(itemId="refund", mode="must" if agent == self.k else "observe")])
        self.inspector.call("PUT", url + "/policy", dict(expectedRevision=policy["revision"], sections=sections))
        lab.model.answers["回归评测"] = {"scores":[dict(itemId="refund", status="pass", reason="符合预期")]}
        return url

    def request(self, question):
        turn = self.lab.turn(question)
        path = "/quality/requests/" + turn["runId"]
        report = await_value(lambda:self.inspector.call("GET", path),
                             lambda r:r["request"]["status"] in ("succeeded", "failed"), timeout=30)
        assert report["request"]["status"] == "succeeded"
        self.deny([self.outside, self.manager], "GET", path)
        return turn, report

    def inspect_and_build(self):
        url = self.setup_release(self.a)
        marker = "SYNTH-" + uid()
        turn, report = self.request("退款 api_key=" + marker)
        run = turn["runId"]
        limited = self.viewer.call("GET", "/quality/requests/" + run)
        assert contains(report["nodes"], "modelRequest") and contains(report["steps"], "modelRequest")
        assert not contains(limited, "modelRequest")
        assert marker not in str(report) and marker not in str(limited)
        self.revoke_evidence(run)
        lab = self.lab
        lab.model.answers["会话深检"] = dict(findings=[dict(itemId="refund", runId=run, nodeId="answer",
                                                            status="fail", evidence=[])])
        closed = lab.call("POST", end(lab, turn), dict(eventId=uid(), lastTurnId=turn["turnId"]), source=True)
        path = "/quality/inspections/" + closed["inspectionId"]
        inspection = wait(self.inspector, path)
        issue = inspection["findings"][0]
        assert issue["status"] == "unknown" and issue["action"] == "review"
        self.deny([self.outside, self.manager], "GET", path)
        body = dict(findingId=issue["findingId"], expectedRevision=inspection["revision"],
                    decision="reject", reason="本次观察不具备证据")
        self.deny([self.editor, self.publisher, self.outside, self.viewer], "POST", path + "/reviews", body)
        assert self.inspector.call("POST", path + "/reviews", body)["reviewId"]
        self.audit(self.inspector, "review")
        body = dict(baseReleaseId=lab.release, dependencySelection=CHANGES[1], cases=[dict(runId=run)])
        self.deny([self.inspector, self.publisher, self.outside, self.viewer], "POST", url + "/repairs", body)
        repair_id = self.editor.call("POST", url + "/repairs", body, 202)["repairId"]
        repair = wait(self.editor, "/quality/repairs/" + repair_id)
        candidate = "/quality/candidates/" + repair["candidateId"]
        assert self.inspector.call("GET", candidate)["candidateId"] == repair["candidateId"]
        replay = "/quality/replays/" + repair["batchIds"][0]
        batch = wait(self.inspector, replay)
        gate = "/quality/gates/" + batch["gateId"]
        assert self.inspector.call("GET", gate)["decision"] == "pass"
        for endpoint in (candidate, replay, gate):
            self.deny([self.manager, self.outside], "GET", endpoint)
        print("已验证稳定版登记、查证、质检复核、候选生成与回归报告授权。")
        return url, repair["candidateId"], batch["gateId"]

    def approve_and_stop(self, url, candidate, gate):
        payload = dict(candidateId=candidate, baselineReleaseId=self.lab.release, gateId=gate,
                       routingMode="user_hash", groupMapping={"A":"A", "B":"B"}, stages=[{"targetBps":100}])
        self.deny([self.responder, self.publisher, self.inspector, self.viewer], "POST", url + "/experiments", payload)
        exp = self.editor.call("POST", url + "/experiments", payload, 201)
        path = "/quality/experiments/" + exp["experimentId"]
        current = self.editor.call("GET", path)
        apply = dict(stageId=current["nextStageId"], fromBps=0, targetBps=100,
                     expectedRevision=current["revision"], reportDigest=current["reportDigest"])
        self.deny([self.viewer, self.inspector, self.responder], "POST", path + "/approvals", apply)
        proposal = self.editor.call("POST", path + "/approvals", apply, 201)
        self.check_approval_scope(path, proposal["approvalId"])
        action = "/quality/approvals/" + proposal["approvalId"] + "/decisions"
        current = self.editor.call("GET", path)
        assert current["activeBps"] == 0 and proposal["requestedBy"] == self.editor.principal["id"]
        body = dict(decision="approve", reason="隔离环境只验权限", expectedRevision=proposal["revision"],
                    experimentRevision=current["revision"])
        self.deny([self.manager, self.viewer, self.inspector, self.responder, self.editor, self.outside], "POST", action, body)
        assert self.publisher.call("GET", path)["activeBps"] == 0
        approved = self.publisher.call("POST", action, body)
        assert approved["decidedBy"] == self.publisher.principal["id"]
        current = self.responder.call("GET", path)
        assert current["activeBps"] == 100
        stop = dict(expectedRevision=current["revision"], reason="隔离验证后停流")
        self.deny([self.publisher, self.editor, self.outside], "POST", path + "/stop", stop)
        assert self.responder.call("POST", path + "/stop", stop)["activeBps"] == 0
        assert self.viewer.call("GET", path)["activeBps"] == 0
        for member, verb in ((self.editor, "apply"), (self.publisher, "approve"), (self.responder, "stop")):
            self.audit(member, verb)
        print("已验证隔离库内申请、独立批准和停流，结束状态为 0。")

    def publish(self):
        # 与 admission.table_attribution 使用同一业务场景。仅通过受权限约束的 HTTP 读写。
        lab = self.lab
        self.setup_release(self.k)
        old = self.inspector.call("GET", self.kb)["chunks"][0]
        turn, report = self.request("退款")
        call = next(c for c in report["calls"] if c["type"] == "knowledge")
        assert call["result"]["hits"][0]["id"] == old["id"]
        node = call["nodeId"]
        lab.model.answers["会话深检"] = dict(findings=[dict(
            runId=turn["runId"], itemId="refund", status="fail", nodeId=node,
            reason="承诺时限已改为 3 天", evidence=[{"nodeId":node}])])
        lab.model.answers["工作流归因"] = dict(rootCause=dict(nodeId=node, fieldPath="content", summary="时限过期"),
            changes=[dict(objectKind="knowledge", nodeId=node, resourceId=self.lib, chunkId=old["id"],
                          fieldPath="content", after={"text":"3 天到账", "tags":["仓储"]})])
        closed = lab.call("POST", end(lab, turn), dict(eventId=uid(), lastTurnId=turn["turnId"]), source=True)
        detail = wait(self.inspector, "/quality/inspections/" + closed["inspectionId"])
        assert any(issue["status"] == "fail" for issue in detail["findings"]), (
            detail.get("status"), detail.get("findings"), detail.get("evidenceGap"), detail.get("error"))
        pending = await_value(lambda:self.inspector.call("GET", "/quality/repairs?agentId=" + self.k)["items"],
                              bool, timeout=20)[0]
        repair = wait(self.inspector, "/quality/repairs/" + pending["repairId"])
        path = "/quality/knowledge-changes/" + repair["knowledgeChangeId"]
        impact = self.publisher.call("GET", path + "/impact")
        assert impact["canPublish"] and len(impact["batchIds"]) == len(impact["references"]) > 0
        denied = [self.manager, self.outside, self.no_library]
        self.deny(denied, "GET", path + "/impact")
        payload = dict(expectedRevision=impact["revision"], impactId=impact["impactId"],
                       impactDigest=impact["impactDigest"], batchIds=impact["batchIds"], reason="隔离表格知识更新")
        self.deny([*denied, self.viewer, self.editor, self.inspector, self.responder], "POST", path + "/publish", payload)
        assert self.inspector.call("GET", self.kb)["chunks"][0] == old
        receipt = self.publisher.call("POST", path + "/publish", payload)
        assert receipt["changedItems"] == [old["id"]]
        current = self.viewer.call("GET", self.kb)["chunks"][0]
        assert current["text"] == "3 天到账" and current["tags"] == ["仓储"]
        assert all(current[k] == old[k] for k in ("original", "metadata", "mapping"))
        self.audit(self.publisher, "publishKnowledge")
        print("已验证按 Agent、知识库及发布权限交叉拒绝与授权发布，更新后重新读取切片。")


def run():
    with Lab(seed=False) as lab:
        matrix = Matrix(lab)
        matrix.edit_and_debug()
        matrix.approve_and_stop(*matrix.inspect_and_build())
        matrix.publish()
        assert not lab.model.writes
        print("AC-042 权限矩阵通过。HTTP 403 次数", matrix.denied, "回环业务写入 0")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mysql", action="store_true", help="使用独立的 MySQL 8.4 临时容器")
    args = parser.parse_args()
    if args.mysql:
        from tests.support.mysql_support import temporary_mysql
        context = temporary_mysql()
    else:
        context = nullcontext()
    with context:
        run()

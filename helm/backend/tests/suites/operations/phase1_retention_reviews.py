"""R12。巡检原文、人工复核、旧幂等快照和团队操作记录在独立临时库中的保留边界。"""
import argparse
from contextlib import nullcontext
import json
import time

from tests.support.mysql_support import dbsql, temporary_mysql
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.standards import end, policy, publish
from tests.support.quality.repairs import until
from tests.support.team import Member, enable


def inspect(lab, marker):
    turn = lab.turn("退货凭据 " + marker)
    assert lab.wait(turn["runId"])["request"]["status"] == "succeeded"
    # 故意提供缺证据的判断，必须等人复核。模型理由和原始证据中都可能有人填写的正文。
    lab.model.answers["会话深检"] = dict(findings=[dict(
        itemId="refund", runId=turn["runId"], status="unknown", nodeId="answer",
        reason="待核对 " + marker, evidence=[{"value": marker}])])
    result = lab.call("POST", end(lab, turn), dict(eventId=uid(), lastTurnId=turn["turnId"]), source=True)
    path = "/inspections/" + result["inspectionId"]
    report = until(lab, path, {"completed"})
    finding, = report["findings"]
    assert finding["status"] == "unknown" and marker in report["lastQuestion"]
    return "/quality" + path, turn["runId"], finding["findingId"]


def reviews():
    with Lab() as lab:
        publish(lab)
        policy(lab, inspection=dict(sampleBps=10000, idleSec=600))
        private, note = "contact-818@example.invalid", "test-review-note-0088"
        waiting, live = "contact-917@example.invalid", "still-current@example.invalid"
        path, run, finding = inspect(lab, private)
        unreviewed, pending_run, pending = inspect(lab, waiting)
        other, _, other_id = inspect(lab, live)
        rt = lab.rt
        manager = Member(rt, enable(rt))
        grant = manager.call("POST", "/team/members", dict(name="复核员", active=True,
                             actions=["view", "review", "evidence"], resources={"agents": [lab.agent]}), 201)
        token = grant["accessKey"]
        member = Member(rt, token)
        submit = path + "/reviews"
        check = member.call("GET", path)
        body = dict(findingId=finding, decision="reject", expectedRevision=check["revision"],
                    reason="复核 " + note, evidenceRefs=[dict(value=private)])
        headers = {"Idempotency-Key": uid()}
        first = member.call("POST", submit, body, 200, headers)
        assert first["effectiveFinding"]["status"] == "rejected"
        assert first["effectiveFinding"]["findingId"] == finding
        assert note not in str(first) and private not in str(first)
        assert first == member.call("POST", submit, body, 200, headers)
        reviewed = member.call("GET", path)["findings"][0]
        assert reviewed["reviews"][0]["reason"] == body["reason"]
        assert reviewed["reviews"][0]["reviewId"] == first["reviewId"]

        # 服务停止后仅修改本次创建的库，模拟历史记录及七天到期。
        mysql = getattr(rt, "mydb", None)

        def sql(query):
            assert rt.port not in (8080, 18080) and rt.process is None
            if mysql:
                assert mysql.startswith("qa_")
                return dbsql(query, mysql).strip()
            if query.startswith("SELECT"):
                return str(lab.sql(query)[0][0])
            lab.edit(query)

        def count(table, field, text):
            return int(sql(f"SELECT count(*) FROM {table} WHERE {field} LIKE '%{text}%'"))

        def document(value):
            data = json.dumps(value, ensure_ascii=False)
            return (f"CAST(CONVERT(0x{data.encode().hex()} USING utf8mb4) AS JSON)" if mysql else
                    "json('" + data.replace("'", "''") + "')")

        def old_command():
            # 旧版 Q14 曾将整个问题快照写入幂等回执。用完整历史形状验证升级清理。
            value = document(reviewed)
            sql(f"UPDATE quality_commands SET doc=json_set(doc,'$.response.effectiveFinding',{value}) "
                f"WHERE doc LIKE '%{first['reviewId']}%'")
            # 换幂等键重试时同一决定可有多个命令回执。
            assert count("quality_commands", "doc", note) >= 1

        rt.end()
        assert not count("team_audit", "reason", note) and not count("quality_commands", "doc", note)
        assert not count("quality_commands", "doc", private)
        old_command()
        sql(f"UPDATE team_audit SET reason='{note}' WHERE object_id LIKE '%{submit}'")
        assert count("team_audit", "reason", note) == 1
        old = int(time.time() * 1000) - 8 * 86_400_000
        sql(f"UPDATE runs SET terminal_ms={old},updated_ms={old},created_ms={old}-50,queued_ms={old}-50 "
            f"WHERE id IN ('{run}','{pending_run}')")
        rt.start()

        def verify():
            reviewer = Member(rt, token)
            redacted = reviewer.call("GET", path)
            item, = redacted["findings"]
            assert item["contentExpired"] and item["reviewStatus"] == "reject"
            saved, = item["reviews"]
            assert saved["decision"] == "reject" and saved["reviewId"] == first["reviewId"]
            assert saved["reviewer"] and saved["at"] and "reason" not in saved and "evidenceRefs" not in saved
            assert private not in str(redacted) and note not in str(redacted)
            items = reviewer.call("GET", "/quality/inspections?agentId=" + lab.agent)["items"]
            assert live in str(items) and all(m not in str(items) for m in (private, waiting, note))
            assert first == reviewer.call("POST", submit, body, 200, headers)
            assert reviewer.call("POST", submit, body, 200)["reviewId"] == first["reviewId"]
            clash = reviewer.call("POST", submit, dict(body, decision="confirm"), 409, headers)
            assert clash["error"]["code"] == "IDEMPOTENCY_CONFLICT"
            pending_state = reviewer.call("GET", unreviewed)
            new = dict(body, expectedRevision=pending_state["revision"], findingId=pending)
            error = reviewer.call("POST", unreviewed + "/reviews", new, 409)
            assert error["error"]["code"] == "EVIDENCE_EXPIRED"
            assert "reviews" not in reviewer.call("GET", unreviewed)["findings"][0]
            return reviewer

        verify()
        rt.end()
        assert not count("team_audit", "reason", note)
        # 兼容旧库只清理了请求表、未处理巡检副本的情形，此时 runs 已不存在。
        assert not count("runs", "id", run)
        location = dict(runId=run, turnId=reviewed["turnId"], message="input")
        proofs = document({"raw": [private], "verified": [dict(location, value=private)]})
        sql(f"UPDATE quality_inspection_turns SET doc=json_set(json_remove(doc,'$.contentExpired'),"
            f"'$.passedItems',{proofs}) WHERE id='{run}'")
        sql(f"UPDATE quality_findings SET doc=json_set(doc,'$.reviews[0].reason','{note}') WHERE id='{finding}'")
        sql(f"UPDATE quality_inspections SET doc=json_set(doc,'$.lastQuestion','{private}') "
            f"WHERE id='{path.rsplit('/', 1)[-1]}'")
        old_command()
        rt.start()
        reviewer = verify()
        proof = reviewer.call("GET", path)["turns"][0]["check"]["passedItems"]
        assert proof == {"verified": [location]}
        fresh = reviewer.call("GET", other)
        assert live in fresh["lastQuestion"]
        reviewer.call("POST", other + "/reviews", dict(findingId=other_id, decision="reject",
                      expectedRevision=fresh["revision"], reason="仍有完整证据"), 200)
        rt.end()
        for table in ("quality_inspections", "quality_inspection_turns", "quality_findings", "quality_commands"):
            for marker in (private, note, waiting):
                assert not count(table, "doc", marker), (table, marker)
        print("R12 新旧巡检和复核正文、幂等副本、团队审计已清理，原决定仍可重试，过期新复核被拒。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mysql", action="store_true")
    with temporary_mysql() if parser.parse_args().mysql else nullcontext():
        reviews()

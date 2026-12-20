"""R12 回执原文随运行到期，回调去重、迟到状态修正与主动补查继续有效。"""
import argparse
import json
import time
from contextlib import nullcontext
from urllib.parse import parse_qs, urlsplit

from tests.support.mysql_support import dbsql, temporary_mysql
from tests.support.quality.refund import provision
from tests.support.identity import stamp, uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.standards import policy
from tests.support.quality.outcomes import event
from tests.support.runtime_support import await_value


PRIVATE = "receipt-user@example.invalid"
FRESH = "control-user@example.invalid"


def setup(lab):
    class Receipt(lab.model.server.RequestHandlerClass):
        def do_GET(self):
            path = urlsplit(self.path)
            operation = parse_qs(path.query).get("op", [f"REFUND-{lab.model.order_index}"])[0]
            memo = FRESH if operation in {"REFUND-2", "REFUND-4"} else PRIVATE
            self.send_json(dict(operationId=operation, status=lab.model.state, displayState="已受理",
                                memo=memo, nested={"note": memo}))

    lab.model.server.RequestHandlerClass = Receipt
    target, fields, _ = provision(lab)
    query = uid()
    definition = dict(name="查询本次回执", method="GET", auth={"mode": "none"}, url=lab.model.url+"/receipt",
                      inputs=[dict(name="operationId", type="string", target="op", **{"in": "query"})],
                      outputs=fields)
    code, asset = lab.rt.api("POST", "/http-apis", dict(id=query, definition=definition))
    assert code == 201, asset
    policy(lab, outcomeMappings=[dict(actionType="refund", targetId=target, operationIdPath="operationId",
        statusPath="response.status", queryStatusField="state", queryApiId=query, queryApiRevision=asset["revision"],
        allowedSources=["node", "query", "callback"], sourcePriority=dict(callback=3, query=2, node=1),
        statusMap=dict(accepted="pending", credited="succeeded", refused="failed"),
        intervalSec=100000, deadlineSec=1000000)])


def run(mysql):
    with temporary_mysql() if mysql else nullcontext(), Lab(seed=False) as lab:
        rt = lab.rt
        assert rt.port not in (8080, 18080)
        if mysql:
            assert rt.mydb.startswith("qa_")
        setup(lab)

        def sql(q):
            if mysql:
                return dbsql(q, rt.mydb)
            if q.startswith("SELECT"):
                return lab.sql(q)[0][0]
            lab.edit(q)

        def read(rid):
            url = f"/outcomes?agentId={lab.agent}&runId={rid}"
            rows = await_value(lambda: lab.call("GET", url)["items"], bool)
            assert len(rows) == 1, rows
            return rows[0]

        def turn(index):
            lab.model.order_index = index
            rid = lab.turn()["runId"]
            assert lab.wait(rid)["request"]["status"] == "succeeded"
            assert read(rid)["operationId"] == f"REFUND-{index}"
            return rid

        def callback(index, version=1, status="accepted"):
            op = f"REFUND-{index}"
            return event(op, status, version, occurredAt=stamp(),
                         payload=dict(operationId=op, response={"status": status}, memo=PRIVATE))

        def post(body, **options):
            return lab.call("POST", f"/agents/{lab.agent}/outcome-events", body, source=True, **options)

        def query(rid, state):
            lab.model.state = state
            row = read(rid)
            body = dict(reason="核验 "+PRIVATE, expectedRevision=row["revision"])
            path = "/outcomes/"+row["outcomeId"]+"/queries"
            attempt = lab.call("POST", path, body)
            return await_value(lambda: read(rid), lambda record: any(
                item["eventId"] == attempt["queryId"] for item in record["events"]))

        def archived(row):
            assert row["contentExpired"] and "queryReason" not in row
            assert PRIVATE not in json.dumps(row)
            for item in row["events"]:
                assert item["contentExpired"] and item["expiredAtMs"] and item["digest"]
                assert not {"payload", "reason", "returnedOperationId"}.intersection(item)

        def no_copies():
            for table in ("quality_outcome_events", "quality_outcomes", "quality_commands"):
                assert int(sql(f"SELECT count(*) FROM {table} WHERE doc LIKE '%{PRIVATE}%'")) == 0, table

        def callback_record(row, body):
            return next(ev for ev in row["events"] if ev["eventId"] == body["eventId"])

        rid = turn(1)
        original, key = callback(1), uid()
        receipt = post(original, key=key)
        assert receipt["status"] == "pending" and not receipt["duplicate"]
        before = query(rid, "accepted")
        assert PRIVATE in before["queryReason"]
        assert {ev["source"] for ev in before["events"]} == {"node", "callback", "query"}
        assert all(PRIVATE in json.dumps(ev["payload"]) for ev in before["events"])
        assert int(sql(f"SELECT count(*) FROM quality_commands WHERE doc LIKE '%{PRIVATE}%'")) == 0
        fresh = turn(2)
        legacy = callback(2)
        assert post(legacy)["status"] == "pending"
        existing = callback_record(read(fresh), legacy)
        assert PRIVATE in json.dumps(existing["payload"])
        orphan = callback(3)
        assert post(orphan)["status"] == "unmatched"

        # 旧版在清理间隔内把过期的回传关联至新请求，升级后按回传接收时间补清，保留同请求的新证据。
        rt.end()
        old = int(time.time()*1000)-8*86_400_000
        sql(f"UPDATE runs SET terminal_ms={old},updated_ms={old},created_ms={old}-50,queued_ms={old}-50 WHERE id='{rid}'")
        sql(f"UPDATE quality_outcome_events SET created_ms={old} WHERE parent_id IS NULL OR id='{existing['id']}'")
        rt.start()
        assert lab.call("GET", "/requests/"+rid)["request"]["contentExpired"]
        after = read(rid)
        archived(after)
        control = read(fresh)
        assert FRESH in json.dumps(control) and "contentExpired" not in control
        migrated = callback_record(control, legacy)
        assert migrated["contentExpired"] and "payload" not in migrated and migrated["digest"] == existing["digest"]
        assert post(legacy)["duplicate"] and control["status"] == "pending"
        fields = ("eventId", "operationId", "source", "status", "occurredAt", "receivedAt", "digest")
        for item in before["events"]:
            saved = next(ev for ev in after["events"] if ev["eventId"] == item["eventId"])
            assert all(saved[k] == item[k] for k in fields)
        no_copies()

        # 两层幂等性。旧命令返回原响应，换键复投靠来源事件去重，换正文拒绝。
        assert post(original, key=key) == receipt
        assert post(original)["duplicate"] and post(orphan)["duplicate"]
        conflict = post({**original, "payload": {**original["payload"], "memo": "changed"}}, code=409)
        assert conflict["error"]["code"] == "IDEMPOTENCY_CONFLICT"
        assert len(read(rid)["events"]) == len(before["events"])

        confirmed = query(rid, "credited")
        assert confirmed["status"] == "succeeded"
        archived(confirmed)
        late = callback(1, 2, "refused")
        assert post(late)["status"] == "failed" and post(late)["duplicate"]
        corrected = read(rid)
        archived(corrected)
        assert corrected["status"] == "failed"
        assert len(corrected["events"]) == len(before["events"])+2
        no_copies()

        # 过期孤立回执随后匹配，保留状态，关联时没有回填原文。
        linked = read(turn(3))
        item = callback_record(linked, orphan)
        assert item["contentExpired"] and "payload" not in item and item["status"] == "pending"
        assert post(orphan)["outcomeId"] == linked["outcomeId"]

        # 捕获两次定期清理之间的竞态。关联时旧记录立即到期，同一操作较新的回传原文不受影响。
        raced = callback(4)
        assert post(raced)["status"] == "unmatched"
        sql(f"UPDATE quality_outcome_events SET created_ms={old} WHERE parent_id IS NULL")
        recent = callback(4, 2)
        recent["payload"]["memo"] = FRESH
        assert post(recent)["status"] == "unmatched"
        active = turn(4)
        def check_attachment():
            row = read(active)
            aged = callback_record(row, raced)
            assert aged["contentExpired"] and "payload" not in aged and aged["status"] == "pending"
            assert post(raced)["duplicate"] and post(raced)["outcomeId"] == row["outcomeId"]
            assert callback_record(row, recent)["payload"]["memo"] == FRESH
            assert PRIVATE not in json.dumps(row)
        check_attachment()
        rt.end()
        rt.start()
        check_attachment()
        archived(read(rid))
        assert read(rid)["status"] == "failed" and post(late)["duplicate"]
        print("R12", "MySQL" if mysql else "SQLite", "回执、补查、迟到修正、未关联回传和跨重启幂等通过")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mysql", action="store_true")
    run(parser.parse_args().mysql)

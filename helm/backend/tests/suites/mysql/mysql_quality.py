"""仅使用新建的隔离 MySQL 和回环替身，按原 HTTP 契约验证质量引擎。"""
import argparse
from unittest.mock import patch

from tests.suites.quality.quality_crosscheck import hash_promotion, identity, review_boundaries
from tests.suites.quality.provenance.quality_guard_replay import run as tool_guard_test
from tests.suites.quality.quality_missing_input import run as missing_input_test
from tests.suites.quality.provenance.quality_provider_evidence import run as provider_evidence_test
from tests.suites.quality.provenance.quality_responses import run as responses_test
from tests.suites.quality.provenance.quality_responses_replay import run as responses_replay_test
from tests.suites.quality.review.quality_review_control import run as review_control_test
from tests.suites.quality.review.quality_review_integrity import run as review_integrity_test
from tests.suites.quality.review.quality_review_knowledge import mixed, serving_versions, tags
from tests.suites.quality.review.quality_review_paths import promotion, two_paths
from tests.suites.quality.review.quality_review_runtime import run as review_runtime_test
from tests.suites.quality.inspection import run as inspection_test
from tests.suites.quality.repairs import run as repairs_test
from tests.suites.quality.replay import run as replay_test
from tests.suites.quality.admission import shared_knowledge, table_attribution
from tests.suites.quality.experiments import run as experiments_test
from tests.support.mysql_support import dbsql, temporary_mysql
from tests.support.quality.quality_support import Lab
from tests.support.runtime_support import Runtime


def fact(rt, query, args=()):
    # 只转换用例已有的只读断言。禁止拼接用例提供的任意 SQL，参数和文本结果均以十六进制传输。
    statements = {
        "SELECT doc FROM quality_releases WHERE id=?": "SELECT HEX(doc) FROM quality_releases WHERE id=",
        "SELECT doc FROM quality_releases WHERE agent_id=?": "SELECT HEX(doc) FROM quality_releases WHERE agent_id=",
        "SELECT doc FROM quality_decisions WHERE agent_id=?": "SELECT HEX(doc) FROM quality_decisions WHERE agent_id=",
        "SELECT id FROM quality_experiments WHERE agent_id=?": "SELECT HEX(id) FROM quality_experiments WHERE agent_id=",
        "SELECT id FROM quality_gates WHERE parent_id=?": "SELECT HEX(id) FROM quality_gates WHERE parent_id=",
        "SELECT json_extract(doc,'$.salt') FROM quality_experiments WHERE id=?":
            "SELECT HEX(JSON_UNQUOTE(JSON_EXTRACT(doc,'$.salt'))) FROM quality_experiments WHERE id=",
        "select count(*) from quality_rollbacks where parent_id=?":
            "SELECT COUNT(*) FROM quality_rollbacks WHERE parent_id=",
    }
    statement = statements[query]
    assert len(args) == 1 and isinstance(args[0], str) and args[0] and rt.mydb
    result = dbsql(statement + "CONVERT(0x" + args[0].encode().hex() + " USING utf8mb4)", rt.mydb)
    if statement.startswith("SELECT COUNT"):
        return [(int(result),)]
    return [(bytes.fromhex(value).decode(),) for value in result.splitlines()]


def shared():
    # 原 gate_boundaries 会直接向 SQLite 写入伪造的评分行。此处走真实申请、回归和发布路径。
    with Lab() as lab:
        shared_knowledge(lab)
        table_attribution(lab)


def crosscheck():
    for case in (identity, review_boundaries, hash_promotion):
        with Lab() as lab:
            case(lab)


def knowledge():
    with Lab(seed=False) as lab:
        tags(lab)
        mixed(lab)
        serving_versions(lab)


def paths():
    for case in (two_paths, promotion):
        with Lab() as lab:
            case(lab)


CASES = {
    "inspection": inspection_test,
    "repair": repairs_test,
    "replay": replay_test,
    "shared": shared,
    "experiments": experiments_test,
    "control": review_control_test,
    "responses": responses_test,
    "continuation": responses_replay_test,
    "tool_guard": tool_guard_test,
    "integrity": review_integrity_test,
    "runtime": review_runtime_test,
    "missing": missing_input_test,
    "provider": provider_evidence_test,
    "crosscheck": crosscheck,
    "knowledge": knowledge,
    "paths": paths,
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--portable",action="store_true",help="在无原生 Jep 的 Linux 宿主跑非函数组")
    parser.add_argument("cases", nargs="*", help="默认全跑，可指定 " + ", ".join(CASES))
    args = parser.parse_args()
    with temporary_mysql(), patch.object(Runtime, "sql", fact):
        for name in args.cases or CASES:
            if args.portable and name=="repair":
                print("repair 需要 Jep 隔离运行时，由原生作业验证。")
                continue
            if name not in CASES:
                parser.error("未知用例 " + name)
            print("MySQL 开始", name, flush=True)
            result = CASES[name]()
            print("MySQL 通过", name, result or "", flush=True)


if __name__ == "__main__":
    main()

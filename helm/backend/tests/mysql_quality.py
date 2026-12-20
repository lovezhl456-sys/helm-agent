"""仅使用新建的隔离 MySQL 和回环替身，按原 HTTP 契约验证质量引擎。"""
import argparse
from unittest.mock import patch

import quality_crosscheck
import quality_guard_replay
import quality_missing_input
import quality_provider_evidence
import quality_responses
import quality_responses_replay
import quality_review_control
import quality_review_integrity
import quality_review_knowledge
import quality_review_paths
import quality_review_runtime
import quality_us2
import quality_us4
import quality_us5
import quality_us6
import quality_us7
from mysql_support import dbsql, temporary_mysql
from quality_support import Lab
from runtime_support import Runtime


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
        quality_us6.shared_knowledge(lab)
        quality_us6.table_attribution(lab)


def crosscheck():
    for case in (quality_crosscheck.identity, quality_crosscheck.review_boundaries, quality_crosscheck.hash_promotion):
        with Lab() as lab:
            case(lab)


def knowledge():
    with Lab(seed=False) as lab:
        quality_review_knowledge.tags(lab)
        quality_review_knowledge.mixed(lab)
        quality_review_knowledge.serving_versions(lab)


def paths():
    for case in (quality_review_paths.two_paths, quality_review_paths.promotion):
        with Lab() as lab:
            case(lab)


CASES = {
    "inspection": quality_us2.run,
    "repair": quality_us4.run,
    "replay": quality_us5.run,
    "shared": shared,
    "experiments": quality_us7.run,
    "control": quality_review_control.run,
    "responses": quality_responses.run,
    "continuation": quality_responses_replay.run,
    "tool_guard": quality_guard_replay.run,
    "integrity": quality_review_integrity.run,
    "runtime": quality_review_runtime.run,
    "missing": quality_missing_input.run,
    "provider": quality_provider_evidence.run,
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

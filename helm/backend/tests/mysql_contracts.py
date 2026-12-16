"""012 在独立 MySQL 8.4 上重用核心 HTTP 契约。每一组都使用独立的新库与本地替身。"""
import argparse
from unittest.mock import patch

import agent_canvas_routes
import agent_preprocessors
import agent_workspace
import api_assets_acceptance
import catalog_operations
import quality_chain
import runtime_acceptance
import source_validation
import team_acceptance
import team_evidence
import workflow_degradation
from quality_support import Lab
from runtime_support import ROOT, Runtime
from mysql_support import dbsql, temporary_mysql, wide


def fact(rt, query, args=()):
    # 只支持旧用例中明确的只读断言。用十六进制处理含换行、引号及中文的文本。
    reads = {
        "select count(*) from run_events where run_id=? and kind='approval.resolved'": "count(*)",
        "select node_id from run_events where run_id=? and kind='node.succeeded' order by seq": "node_id",
        "SELECT payload_json FROM run_events WHERE run_id=? AND kind='node.degraded' ORDER BY seq": "payload_json",
        "SELECT vars_json FROM agent_scoped_sessions WHERE scope_key=?": "vars_json",
    }
    field=reads[query]
    assert len(args)==1
    param="CONVERT(0x"+args[0].encode().hex()+" USING utf8mb4)"
    read=query.replace("?",param)
    if field=="count(*)":
        return [(int(dbsql(read,rt.mydb)),)]
    result=dbsql(read.replace(field,"HEX("+field+")",1),rt.mydb)
    return [(bytes.fromhex(value).decode(),) for value in result.splitlines()]


SERVICE=ROOT/"deploy/java-test-service.sh"


def core():
    rt=Runtime(SERVICE)
    try:
        rt.start()
        runtime_acceptance.core(rt)
        runtime_acceptance.graph_limits(rt)
    finally:
        rt.close()


def catalog():
    with Lab(seed=False) as lab:
        catalog_operations.cases(lab,wide)


CASES={
    "core":core, "validation":lambda:source_validation.exercise(SERVICE),
    "teams":team_acceptance.run, "evidence":team_evidence.run, "catalog":catalog,
    "routes":agent_canvas_routes.main, "preprocessors":agent_preprocessors.run,
    "degradation":workflow_degradation.run, "agents":agent_workspace.main,
    "apis":lambda:api_assets_acceptance.run(SERVICE), "quality":quality_chain.run,
}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases",nargs="*",help="默认全跑，可指定 "+", ".join(CASES))
    args=parser.parse_args()
    with temporary_mysql(),patch.object(Runtime,"sql",fact):
        for name in args.cases or CASES:
            if name not in CASES:parser.error("未知用例 "+name)
            CASES[name]()
            print("MySQL 通过",name,flush=True)


if __name__=="__main__":
    main()

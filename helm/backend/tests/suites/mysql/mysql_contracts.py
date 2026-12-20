"""012 在独立 MySQL 8.4 上重用核心 HTTP 契约。每一组都使用独立的新库与本地替身。"""
import argparse
from unittest.mock import patch

from tests.suites.agents.agent_canvas_routes import main as agent_canvas_routes_test
from tests.suites.agents.agent_preprocessors import run as agent_preprocessors_test
from tests.suites.agents.agent_workspace import main as agent_workspace_test
from tests.suites.integrations.api_assets_acceptance import run as api_assets_acceptance_test
from tests.suites.catalog.catalog_operations import cases as catalog_cases
from tests.suites.quality.quality_chain import run as chain_test
from tests.suites.execution.runtime_acceptance import core as runtime_core, graph_limits
from tests.suites.workflows.source_validation import exercise as source_validation_test
from tests.suites.team.team_acceptance import run as team_acceptance_test
from tests.suites.team.team_evidence import run as team_evidence_test
from tests.suites.workflows.workflow_degradation import run as workflow_degradation_test
from tests.support.quality.quality_support import Lab
from tests.support.runtime_support import ROOT, Runtime
from tests.support.mysql_support import dbsql, temporary_mysql, wide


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
        runtime_core(rt)
        graph_limits(rt)
    finally:
        rt.close()


def catalog():
    with Lab(seed=False) as lab:
        catalog_cases(lab,wide)


CASES={
    "core":core, "validation":lambda:source_validation_test(SERVICE),
    "teams":team_acceptance_test, "evidence":team_evidence_test, "catalog":catalog,
    "routes":agent_canvas_routes_test, "preprocessors":agent_preprocessors_test,
    "degradation":workflow_degradation_test, "agents":agent_workspace_test,
    "apis":lambda:api_assets_acceptance_test(SERVICE), "quality":chain_test,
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

#!/bin/sh
# 从源码构建，在临时数据库和本机测试替身上核对交付契约。
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
run_test() {
    module=$1
    shift
    python3 -B -m "tests.$module" "$@"
}

run_test suites.contracts.static_contracts
if [ -z "${JAVA_HOME:-}" ] && [ -x target/java-toolchain/jdk/bin/java ]; then
    JAVA_HOME="$PWD/target/java-toolchain/jdk"
fi
export JAVA_HOME
if [ "${HELM_CHECK_BUILT:-}" = 1 ]; then
    test -s target/model-ui-service.jar
elif [ -x target/java-toolchain/maven/bin/mvn ]; then
    target/java-toolchain/maven/bin/mvn -B -ntp "-Dmaven.repo.local=$PWD/target/maven-repository" package
else
    mvn -B -ntp package
fi
python3 -B deploy/module_boundaries.py --jar target/model-ui-service.jar
service=deploy/java-test-service.sh
for suite in core workspace providers; do
    run_test suites.execution.runtime_acceptance "$service" "$suite"
done
run_test suites.workflows.breakpoint_acceptance "$service"
run_test suites.workflows.source_validation "$service"
run_test suites.agents.agent_canvas_routes
run_test suites.agents.agent_preprocessors
run_test suites.workflows.workflow_degradation

if [ "${1:-}" = "--implementation" ] || [ "${1:-}" = "--quality" ]; then
    run_test suites.agents.agent_sources
    run_test suites.workflows.workflow_revision_status
    run_test suites.workflows.routing_boundaries
    run_test suites.agents.agent_session_guard
    run_test suites.execution.request_index
    run_test suites.execution.transaction_events
    run_test suites.mobility.mobility_routing
    run_test suites.mobility.mobility_sessions
    run_test suites.catalog.catalog_acceptance
    run_test suites.catalog.catalog_schema
    run_test suites.knowledge.knowledge_paging
    run_test suites.execution.replay_session
    run_test suites.quality.review.quality_review_paths
fi
if [ "${1:-}" = "--quality" ]; then
    run_test suites.agents.agent_workspace
    run_test suites.integrations.api_assets_acceptance "$service"
    run_test suites.integrations.functions_acceptance "$service"
    run_test suites.knowledge.knowledge_acceptance "$service"
    run_test quality_acceptance --suite all
fi

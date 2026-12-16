#!/bin/sh
# 从源码构建，在临时数据库和本机测试替身上核对交付契约。
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
python3 tests/static_contracts.py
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
service=deploy/java-test-service.sh
for suite in core workspace providers; do
    python3 tests/runtime_acceptance.py "$service" "$suite"
done
for test in breakpoint_acceptance source_validation; do
    python3 "tests/$test.py" "$service"
done
python3 tests/agent_canvas_routes.py
python3 tests/agent_preprocessors.py
python3 tests/workflow_degradation.py
if [ "${1:-}" = "--implementation" ] || [ "${1:-}" = "--quality" ]; then
    for test in agent_sources workflow_revision_status routing_boundaries agent_session_guard \
        request_index mobility_routing mobility_sessions catalog_acceptance catalog_schema \
        knowledge_paging replay_session quality_review_paths; do
        python3 "tests/$test.py"
    done
fi
if [ "${1:-}" = "--quality" ]; then
    python3 tests/agent_workspace.py
    python3 tests/api_assets_acceptance.py "$service"
    python3 tests/functions_acceptance.py "$service"
    python3 tests/knowledge_acceptance.py "$service"
    python3 tests/quality_acceptance.py --suite all
fi

"""仅在本进程创建的临时 MySQL 8.4 上复验业务补查、工具、模板、共享知识和跨阶段切换。"""
from unittest.mock import patch

import quality_knowledge_evidence
import quality_outcome_evidence
import quality_review_knowledge
import quality_tool_evidence
import quality_us3
from mysql_support import dbsql, temporary_mysql
from quality_support import Lab


def evidence_edit(lab, sql, args):
    # 精确限定测试允许模拟的旧档案和错配回执，拒绝其他 SQL。
    allowed = {
        "UPDATE quality_outcomes SET doc=json_set(doc,'$.mapping',json(?)) WHERE id=?":
            "UPDATE quality_outcomes SET doc=JSON_SET(doc,'$.mapping',CAST({} AS JSON)) WHERE id={}",
        "UPDATE quality_outcomes SET doc=json_set(doc,'$.dueMs',0) WHERE id=?":
            "UPDATE quality_outcomes SET doc=JSON_SET(doc,'$.dueMs',0) WHERE id={}",
        "UPDATE quality_decisions SET doc=json_set(doc, ?, ?) WHERE id=?":
            "UPDATE quality_decisions SET doc=JSON_SET(doc, {}, {}) WHERE id={}",
        "UPDATE quality_gates SET doc=json_remove(doc, '$.changeCoverage[0].evidenceVersion') WHERE id=?":
            "UPDATE quality_gates SET doc=JSON_REMOVE(doc, '$.changeCoverage[0].evidenceVersion') WHERE id={}",
    }
    assert lab.rt.mydb.startswith('qa_') and lab.rt.port not in (8080, 18080)
    values = [str(v) if type(v) is int else f'CONVERT(0x{v.encode().hex()} USING utf8mb4)' for v in args]
    result = dbsql(allowed[sql].format(*values) + '; SELECT ROW_COUNT()', lab.rt.mydb)
    assert result.strip() == '1'


if __name__ == '__main__':
    with temporary_mysql(), patch.object(Lab, 'edit', evidence_edit):
        for module in (quality_us3, quality_outcome_evidence, quality_tool_evidence, quality_knowledge_evidence):
            module.run()
            print('MySQL', module.__name__, '通过', flush=True)
        with Lab(seed=False) as lab:
            quality_review_knowledge.serving_versions(lab)
            print('MySQL 两次知识发布产生三个阶段统计分段，旧报告不能扩量。', flush=True)

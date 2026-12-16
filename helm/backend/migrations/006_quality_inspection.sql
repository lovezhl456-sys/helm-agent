-- 评测标准可回溯到任意业务时点。运行历史清理不删除检查证据。
CREATE TABLE quality_policies (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE TABLE quality_policy_history (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE TABLE quality_standards (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE TABLE quality_inspections (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE TABLE quality_inspection_turns (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE TABLE quality_findings (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE TABLE quality_outcome_rules (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE TABLE quality_outcome_events (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE TABLE quality_outcomes (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE TABLE quality_outcome_inputs (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE UNIQUE INDEX uq_quality_policy ON quality_policies(agent_id);
CREATE UNIQUE INDEX uq_quality_policy_history ON quality_policy_history(agent_id, json_extract(doc,'$.policyRevision'));
CREATE UNIQUE INDEX uq_quality_standard_version ON quality_standards(agent_id, json_extract(doc,'$.standardVersion')) WHERE state='published';
CREATE UNIQUE INDEX uq_quality_standard_start ON quality_standards(agent_id, json_extract(doc,'$.effectiveMs')) WHERE state='published';
CREATE INDEX ix_quality_standard_job ON quality_standards(state,updated_ms);
CREATE UNIQUE INDEX uq_quality_inspection_session ON quality_inspections(parent_id);
CREATE INDEX ix_quality_inspection_progress ON quality_inspections(state,updated_ms);
CREATE INDEX ix_quality_inspection_agent ON quality_inspections(agent_id,created_ms);
CREATE INDEX ix_quality_inspection_turns ON quality_inspection_turns(parent_id,created_ms);
CREATE UNIQUE INDEX uq_quality_issue ON quality_findings(agent_id, parent_id, json_extract(doc,'$.issueKey'));
CREATE INDEX ix_quality_finding_agent ON quality_findings(agent_id,updated_ms);
CREATE INDEX ix_quality_finding_run ON quality_findings(agent_id,json_extract(doc,'$.runId'));
CREATE INDEX ix_quality_policy_at ON quality_policy_history(agent_id,created_ms);
CREATE UNIQUE INDEX uq_quality_outcome_rule ON quality_outcome_rules(agent_id,json_extract(doc,'$.policyRevision'),json_extract(doc,'$.actionType'));
CREATE UNIQUE INDEX uq_quality_biz_event ON quality_outcome_events(agent_id,json_extract(doc,'$.source'),json_extract(doc,'$.eventId'));
CREATE INDEX ix_quality_biz_early ON quality_outcome_events(agent_id,json_extract(doc,'$.actionType'),json_extract(doc,'$.operationId'),parent_id);
CREATE INDEX ix_quality_outcome_history ON quality_outcome_events(parent_id,created_ms);
CREATE UNIQUE INDEX uq_quality_operation ON quality_outcomes(agent_id,json_extract(doc,'$.actionType'),json_extract(doc,'$.operationId'));
CREATE INDEX ix_quality_outcome_query ON quality_outcomes(state,json_extract(doc,'$.dueMs'));
CREATE INDEX ix_quality_outcome_request ON quality_outcomes(parent_id);
CREATE INDEX ix_quality_outcome_inputs ON quality_outcome_inputs(parent_id);

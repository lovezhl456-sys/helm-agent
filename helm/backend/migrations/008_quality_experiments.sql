-- 阶段、审批和切流回执分别落库。回滚以实验修订作并发屏障。
CREATE TABLE quality_experiments (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE TABLE quality_assignments (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE TABLE quality_exposures (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE TABLE quality_approvals (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE TABLE quality_effects (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE TABLE quality_rollbacks (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE TABLE quality_stages (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE TABLE quality_metrics (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE TABLE quality_reports (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE UNIQUE INDEX uq_quality_active_agent ON quality_experiments(agent_id) WHERE state IN ('created','active');
CREATE UNIQUE INDEX uq_quality_assignment ON quality_assignments(parent_id,json_extract(doc,'$.sessionKey'));
CREATE INDEX ix_quality_exposure_stage ON quality_exposures(parent_id,json_extract(doc,'$.stageId'),created_ms);
CREATE UNIQUE INDEX uq_quality_exposure ON quality_exposures(json_extract(doc,'$.runId'));
CREATE UNIQUE INDEX uq_quality_approval_pending ON quality_approvals(parent_id) WHERE state IN ('pending','approved');
CREATE INDEX ix_quality_approval_agent ON quality_approvals(agent_id,created_ms);
CREATE UNIQUE INDEX uq_quality_receipt ON quality_effects(json_extract(doc,'$.source'),json_extract(doc,'$.eventId'));
CREATE INDEX ix_quality_effect_scope ON quality_effects(parent_id,created_ms);
CREATE UNIQUE INDEX uq_quality_stop ON quality_rollbacks(parent_id,json_extract(doc,'$.epoch'));
CREATE UNIQUE INDEX uq_quality_stage_order ON quality_stages(parent_id,json_extract(doc,'$.position'));
CREATE UNIQUE INDEX uq_quality_metric ON quality_metrics(parent_id,json_extract(doc,'$.metricId'));
CREATE INDEX ix_quality_report ON quality_reports(parent_id,created_ms);

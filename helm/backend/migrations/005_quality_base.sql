-- 运行日志按原周期清理，质量证据独立留存，避免跨周期级联删除。
CREATE TABLE quality_commands (
    id TEXT PRIMARY KEY NOT NULL,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE INDEX quality_commands_scope ON quality_commands(agent_id,created_ms,id);
CREATE INDEX quality_commands_parent ON quality_commands(parent_id,created_ms);
CREATE TABLE quality_jobs (
    id TEXT PRIMARY KEY NOT NULL,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE INDEX quality_jobs_scope ON quality_jobs(agent_id,created_ms,id);
CREATE INDEX quality_jobs_parent ON quality_jobs(parent_id,created_ms);
CREATE TABLE quality_releases (
    id TEXT PRIMARY KEY NOT NULL,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE INDEX quality_releases_scope ON quality_releases(agent_id,created_ms,id);
CREATE INDEX quality_releases_parent ON quality_releases(parent_id,created_ms);
CREATE TABLE quality_bindings (
    id TEXT PRIMARY KEY NOT NULL,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE INDEX quality_bindings_scope ON quality_bindings(agent_id,created_ms,id);
CREATE INDEX quality_bindings_parent ON quality_bindings(parent_id,created_ms);
CREATE TABLE quality_sessions (
    id TEXT PRIMARY KEY NOT NULL,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE INDEX quality_sessions_scope ON quality_sessions(agent_id,created_ms,id);
CREATE INDEX quality_sessions_parent ON quality_sessions(parent_id,created_ms);
CREATE TABLE quality_requests (
    id TEXT PRIMARY KEY NOT NULL,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE INDEX quality_requests_scope ON quality_requests(agent_id,created_ms,id);
CREATE INDEX quality_requests_parent ON quality_requests(parent_id,created_ms);
CREATE TABLE quality_steps (
    id TEXT PRIMARY KEY NOT NULL,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE INDEX quality_steps_scope ON quality_steps(agent_id,created_ms,id);
CREATE INDEX quality_steps_parent ON quality_steps(parent_id,created_ms);
CREATE TABLE quality_calls (
    id TEXT PRIMARY KEY NOT NULL,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE INDEX quality_calls_scope ON quality_calls(agent_id,created_ms,id);
CREATE INDEX quality_calls_parent ON quality_calls(parent_id,created_ms);
CREATE UNIQUE INDEX quality_sessions_external ON quality_sessions(
 agent_id,json_extract(doc,'$.sourceSystem'),json_extract(doc,'$.channel'),json_extract(doc,'$.trafficSource'),json_extract(doc,'$.sessionId'));
CREATE UNIQUE INDEX quality_one_turn ON quality_requests(parent_id,json_extract(doc,'$.turnId'));
CREATE INDEX quality_request_state ON quality_requests(state,updated_ms);
CREATE INDEX quality_active_jobs ON quality_jobs(state,updated_ms);
CREATE UNIQUE INDEX quality_step_instance ON quality_steps(parent_id,json_extract(doc,'$.instancePath'));
CREATE UNIQUE INDEX quality_call_attempt ON quality_calls(parent_id,json_extract(doc,'$.attemptId'));
CREATE UNIQUE INDEX quality_adopted_call ON quality_calls(parent_id,json_extract(doc,'$.callId')) WHERE json_extract(doc,'$.selectedAttempt')=1;
CREATE UNIQUE INDEX quality_single_binding ON quality_bindings(agent_id);

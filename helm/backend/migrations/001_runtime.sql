-- 首版工作流运行库；建表与 user_version 的更新由同一迁移事务提交。
PRAGMA foreign_keys = ON;

CREATE TABLE runs (
    id TEXT PRIMARY KEY NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    request_hash TEXT NOT NULL,
    graph_hash TEXT NOT NULL,
    name TEXT NOT NULL,
    graph_json TEXT NOT NULL CHECK (json_valid(graph_json)),
    input_text TEXT NOT NULL,
    engine_version TEXT NOT NULL,
    model_profile_json TEXT NOT NULL CHECK (json_valid(model_profile_json)),
    status TEXT NOT NULL CHECK (status IN ('queued','running','waiting_approval','succeeded','failed','cancelled')),
    last_seq INTEGER NOT NULL DEFAULT 0 CHECK (last_seq >= 0),
    created_ms INTEGER NOT NULL,
    queued_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    terminal_ms INTEGER,
    outputs_json TEXT CHECK (outputs_json IS NULL OR json_valid(outputs_json)),
    error_json TEXT CHECK (error_json IS NULL OR json_valid(error_json)),
    CHECK ((status IN ('succeeded','failed','cancelled')) = (terminal_ms IS NOT NULL))
);
CREATE INDEX runs_queue ON runs(status,queued_ms,id);
CREATE INDEX runs_recent ON runs(created_ms DESC,id DESC);
CREATE INDEX runs_expiry ON runs(terminal_ms) WHERE terminal_ms IS NOT NULL;

CREATE TABLE run_nodes (
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    node_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    node_type TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending','running','waiting_approval','succeeded','skipped','failed','cancelled')),
    input_json TEXT CHECK (input_json IS NULL OR json_valid(input_json)),
    output_json TEXT CHECK (output_json IS NULL OR json_valid(output_json)),
    note TEXT,
    error_json TEXT CHECK (error_json IS NULL OR json_valid(error_json)),
    started_ms INTEGER,
    ended_ms INTEGER,
    PRIMARY KEY (run_id,node_id),
    UNIQUE (run_id,ordinal)
);

CREATE TABLE taken_edges (
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    edge_id TEXT NOT NULL,
    from_node TEXT NOT NULL,
    port TEXT NOT NULL,
    to_node TEXT NOT NULL,
    PRIMARY KEY (run_id,edge_id),
    FOREIGN KEY (run_id,from_node) REFERENCES run_nodes(run_id,node_id) ON DELETE CASCADE,
    FOREIGN KEY (run_id,to_node) REFERENCES run_nodes(run_id,node_id) ON DELETE CASCADE
);

CREATE TABLE approvals (
    id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending','approved','rejected','cancelled')),
    prompt TEXT NOT NULL,
    created_ms INTEGER NOT NULL,
    decided_ms INTEGER,
    UNIQUE (run_id,node_id),
    FOREIGN KEY (run_id,node_id) REFERENCES run_nodes(run_id,node_id) ON DELETE CASCADE,
    CHECK ((status='pending') = (decided_ms IS NULL))
);
CREATE UNIQUE INDEX one_pending_approval ON approvals(run_id) WHERE status='pending';

CREATE TABLE model_calls (
    attempt_id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('dispatching','succeeded','failed','unknown')),
    provider_label TEXT NOT NULL,
    requested_model TEXT NOT NULL,
    request_json TEXT NOT NULL CHECK (json_valid(request_json)),
    returned_model TEXT,
    completion_id TEXT,
    provider_request_id TEXT,
    finish_reason TEXT,
    usage_json TEXT CHECK (usage_json IS NULL OR json_valid(usage_json)),
    http_status INTEGER,
    intent_ms INTEGER NOT NULL,
    finished_ms INTEGER,
    UNIQUE (run_id,node_id),
    FOREIGN KEY (run_id,node_id) REFERENCES run_nodes(run_id,node_id) ON DELETE CASCADE
);

CREATE TABLE run_events (
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL CHECK (seq > 0),
    kind TEXT NOT NULL,
    node_id TEXT,
    edge_id TEXT,
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json)),
    at_ms INTEGER NOT NULL,
    PRIMARY KEY (run_id,seq)
);

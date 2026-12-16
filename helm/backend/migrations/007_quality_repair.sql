CREATE TABLE quality_repairs (
    id TEXT PRIMARY KEY NOT NULL,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE INDEX quality_repairs_owner ON quality_repairs(agent_id,created_ms,id);
CREATE INDEX quality_repairs_parent ON quality_repairs(parent_id,created_ms,id);

CREATE TABLE quality_changes (
    id TEXT PRIMARY KEY NOT NULL,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE INDEX quality_changes_owner ON quality_changes(agent_id,created_ms,id);
CREATE INDEX quality_changes_parent ON quality_changes(parent_id,created_ms,id);

CREATE TABLE quality_batches (
    id TEXT PRIMARY KEY NOT NULL,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE INDEX quality_batches_owner ON quality_batches(agent_id,created_ms,id);
CREATE INDEX quality_batches_parent ON quality_batches(parent_id,created_ms,id);

CREATE TABLE quality_cases (
    id TEXT PRIMARY KEY NOT NULL,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE INDEX quality_cases_owner ON quality_cases(agent_id,created_ms,id);
CREATE INDEX quality_cases_parent ON quality_cases(parent_id,created_ms,id);

CREATE TABLE quality_decisions (
    id TEXT PRIMARY KEY NOT NULL,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE INDEX quality_decisions_owner ON quality_decisions(agent_id,created_ms,id);
CREATE INDEX quality_decisions_parent ON quality_decisions(parent_id,created_ms,id);

CREATE TABLE quality_knowledge_changes (
    id TEXT PRIMARY KEY NOT NULL,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE INDEX quality_knowledge_changes_owner ON quality_knowledge_changes(agent_id,created_ms,id);
CREATE INDEX quality_knowledge_changes_parent ON quality_knowledge_changes(parent_id,created_ms,id);

CREATE TABLE quality_impacts (
    id TEXT PRIMARY KEY NOT NULL,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE INDEX quality_impacts_owner ON quality_impacts(agent_id,created_ms,id);
CREATE INDEX quality_impacts_parent ON quality_impacts(parent_id,created_ms,id);

CREATE TABLE quality_gates (
    id TEXT PRIMARY KEY NOT NULL,
    agent_id TEXT NOT NULL,
    parent_id TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    doc TEXT NOT NULL CHECK(json_valid(doc))
);
CREATE INDEX quality_gates_owner ON quality_gates(agent_id,created_ms,id);
CREATE INDEX quality_gates_parent ON quality_gates(parent_id,created_ms,id);

CREATE UNIQUE INDEX quality_repairs_finding ON quality_repairs(agent_id,json_extract(doc,'$.issueKey')) WHERE json_extract(doc,'$.issueKey') IS NOT NULL;
CREATE INDEX quality_repairs_queue ON quality_repairs(state,created_ms);
CREATE UNIQUE INDEX quality_changes_task ON quality_changes(parent_id);
CREATE INDEX quality_batches_queue ON quality_batches(state,created_ms);
CREATE UNIQUE INDEX quality_batches_auto ON quality_batches(parent_id,agent_id,coalesce(json_extract(doc,'$.impactId'),'')) WHERE json_extract(doc,'$.automatic')=1;
CREATE UNIQUE INDEX quality_cases_side ON quality_cases(parent_id,json_extract(doc,'$.caseId'),json_extract(doc,'$.side'));
CREATE UNIQUE INDEX quality_decisions_call ON quality_decisions(parent_id,json_extract(doc,'$.index'));
CREATE UNIQUE INDEX quality_gates_batch ON quality_gates(parent_id);
CREATE UNIQUE INDEX quality_impacts_agent ON quality_impacts(parent_id,agent_id);
CREATE INDEX quality_knowledge_by_library ON quality_knowledge_changes(json_extract(doc,'$.libraryId'),state);

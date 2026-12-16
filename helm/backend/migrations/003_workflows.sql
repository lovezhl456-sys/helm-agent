CREATE TABLE workflows (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    graph_json TEXT NOT NULL CHECK (json_valid(graph_json)),
    graph_hash TEXT NOT NULL,
    create_hash TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    deleted_ms INTEGER
);
CREATE INDEX workflows_recent ON workflows(updated_ms DESC,id DESC) WHERE deleted_ms IS NULL;
ALTER TABLE runs ADD COLUMN workflow_id TEXT REFERENCES workflows(id);
ALTER TABLE runs ADD COLUMN workflow_revision INTEGER;
CREATE INDEX runs_by_workflow ON runs(workflow_id,created_ms DESC,id DESC);
ALTER TABLE run_nodes ADD COLUMN node_name TEXT NOT NULL DEFAULT '';
UPDATE run_nodes AS n SET node_name = COALESCE((
    SELECT json_extract(j.value,'$.name') FROM runs r, json_each(r.graph_json,'$.nodes') j
    WHERE r.id=n.run_id AND json_extract(j.value,'$.id')=n.node_id
),n.node_id);
CREATE INDEX run_nodes_by_type_state ON run_nodes(node_type,status,run_id);
CREATE INDEX run_events_by_node ON run_events(run_id,node_id,seq);

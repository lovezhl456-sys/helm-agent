CREATE TABLE mcp_servers (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  endpoint TEXT NOT NULL,
  bearer TEXT NOT NULL,
  tools TEXT NOT NULL CHECK(json_valid(tools)),
  revision INTEGER NOT NULL
);

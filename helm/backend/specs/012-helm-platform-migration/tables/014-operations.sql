-- 团队功能未启用时没有 team_settings 行。撤权通过成员修订立即作废已有会话。
CREATE TABLE team_settings (
    singleton TINYINT NOT NULL PRIMARY KEY,
    workspace VARCHAR(191) NOT NULL,
    separate TINYINT NOT NULL,
    revision BIGINT NOT NULL,
    CHECK (singleton=1 AND separate IN (0,1) AND revision>=1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE team_members (
    id VARCHAR(191) NOT NULL PRIMARY KEY,
    name VARCHAR(191) NOT NULL,
    secret_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
    actions LONGTEXT NOT NULL,
    resources LONGTEXT NOT NULL,
    active TINYINT NOT NULL,
    revision BIGINT NOT NULL,
    CHECK (JSON_VALID(actions) AND JSON_VALID(resources) AND active IN (0,1) AND revision>=1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE team_tasks (
    id VARCHAR(191) NOT NULL PRIMARY KEY,
    agent_id VARCHAR(191) NOT NULL,
    owner_id VARCHAR(191) NOT NULL,
    kind VARCHAR(96) NOT NULL,
    note LONGTEXT NOT NULL,
    evidence_id VARCHAR(191) NOT NULL,
    object_revision BIGINT NOT NULL,
    revision BIGINT NOT NULL,
    updated_ms BIGINT NOT NULL,
    KEY team_tasks_owner(owner_id,updated_ms,id),
    KEY team_tasks_agent(agent_id,updated_ms,id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE team_audit (
    id VARCHAR(191) NOT NULL PRIMARY KEY,
    member_id VARCHAR(191) NOT NULL,
    action VARCHAR(96) NOT NULL,
    object_id VARCHAR(512) NOT NULL,
    reason LONGTEXT NOT NULL,
    result INT NOT NULL,
    created_ms BIGINT NOT NULL,
    KEY team_audit_member(member_id,created_ms,id),
    KEY team_audit_object(object_id,created_ms,id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE resource_evidence (
    id VARCHAR(191) NOT NULL PRIMARY KEY,
    kind VARCHAR(32) NOT NULL,
    resource_id VARCHAR(512) NOT NULL,
    revision VARCHAR(191) NOT NULL,
    environment VARCHAR(191) NOT NULL,
    method VARCHAR(191) NOT NULL,
    success TINYINT NOT NULL,
    result LONGTEXT NOT NULL,
    created_ms BIGINT NOT NULL,
    CHECK (success IN (0,1)),
    KEY resource_evidence_lookup(kind,resource_id,created_ms)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

-- 已移除服务仍保留原修订及授权目的。密钥单独挂载，空凭据用 NULL 引用。
CREATE TABLE mcp_server_versions (
    server_id VARCHAR(191) NOT NULL,
    revision BIGINT NOT NULL,
    endpoint LONGTEXT NOT NULL,
    bearer_ref VARCHAR(191) NULL,
    PRIMARY KEY (server_id,revision)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

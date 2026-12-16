-- 交接身份与运行租约分离。不同库即使复用了同一个代次名，也不能互相解锁。
CREATE TABLE helm_handoffs (
    singleton_id TINYINT UNSIGNED NOT NULL,
    target_token CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    source_token CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
    server_binding BINARY(32) NULL,
    snapshot_fingerprint BINARY(32) NULL,
    phase ENUM('independent','draining','sealed','owned','retired') NOT NULL DEFAULT 'independent',
    import_guard ENUM('clear','pending','verified','rejected') NOT NULL DEFAULT 'clear',
    updated_ms BIGINT NOT NULL,
    PRIMARY KEY (singleton_id),
    CONSTRAINT ck_handoff_single CHECK (singleton_id=1),
    CONSTRAINT ck_handoff_source CHECK (
        (phase='independent' AND source_token IS NULL AND server_binding IS NULL)
        OR (phase<>'independent' AND source_token IS NOT NULL AND server_binding IS NOT NULL)
    ),
    CONSTRAINT ck_handoff_snapshot CHECK (phase NOT IN ('sealed','owned') OR snapshot_fingerprint IS NOT NULL)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

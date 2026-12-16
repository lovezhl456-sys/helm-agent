-- 013 对 012 的增量。原 73 表设计不重写，在原脚本之后单独执行和登记。
-- 兼容 legacy: 前缀的历史不完整会话。不能向 runs 建级联外键。
CREATE TABLE agent_expired_turns (
    id VARCHAR(191) NOT NULL,
    session_id VARCHAR(191) NOT NULL,
    PRIMARY KEY (id),
    KEY expired_by_session (session_id),
    CONSTRAINT fk_expired_session FOREIGN KEY (session_id) REFERENCES agent_sessions(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

-- 请求摘要保留原十六进制值。重试返回原提交回执，不能从当前内容重新拼接。
CREATE TABLE kb_submissions (
    id VARCHAR(191) NOT NULL,
    library_id VARCHAR(191) NOT NULL,
    request_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    receipt LONGTEXT NOT NULL,
    PRIMARY KEY (id),
    KEY ix_submission_library (library_id),
    CONSTRAINT fk_submission_library FOREIGN KEY (library_id) REFERENCES kb_libraries(id) ON DELETE CASCADE,
    CONSTRAINT ck_submission_receipt CHECK (JSON_VALID(receipt))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

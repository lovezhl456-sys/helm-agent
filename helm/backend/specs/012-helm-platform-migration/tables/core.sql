-- Helm 012 规格附件。MySQL 8.4，InnoDB，16 KiB 页，在已选定的空 schema 中按本文件顺序建表。
-- 业务 ID 继承各表的 utf8mb4_0900_bin。导入使用显式列名，JSON 原文及历史毫秒均由源库提供。

CREATE TABLE `workflows` (
    `id` VARCHAR(191) NOT NULL,
    `name` LONGTEXT NOT NULL,
    `graph_json` LONGTEXT NOT NULL,
    `graph_hash` LONGTEXT NOT NULL,
    `create_hash` LONGTEXT NOT NULL,
    `revision` BIGINT NOT NULL,
    `created_ms` BIGINT NOT NULL,
    `updated_ms` BIGINT NOT NULL,
    `deleted_ms` BIGINT NULL,
    PRIMARY KEY (`id`),
    KEY `workflows_recent` (`deleted_ms`, `updated_ms` DESC, `id` DESC),
    CONSTRAINT `ck_core_workflow_graph` CHECK (JSON_VALID(`graph_json`)),
    CONSTRAINT `ck_core_workflow_revision` CHECK (`revision` >= 1)
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE `runs` (
    `id` VARCHAR(191) NOT NULL,
    `idempotency_key` VARCHAR(191) NOT NULL,
    `request_hash` LONGTEXT NOT NULL,
    `graph_hash` LONGTEXT NOT NULL,
    `name` LONGTEXT NOT NULL,
    `graph_json` LONGTEXT NOT NULL,
    `input_text` LONGTEXT NOT NULL,
    `engine_version` LONGTEXT NOT NULL,
    `model_profile_json` LONGTEXT NOT NULL,
    `status` VARCHAR(24) NOT NULL,
    `last_seq` BIGINT NOT NULL DEFAULT 0,
    `created_ms` BIGINT NOT NULL,
    `queued_ms` BIGINT NOT NULL,
    `updated_ms` BIGINT NOT NULL,
    `terminal_ms` BIGINT NULL,
    `outputs_json` LONGTEXT NULL,
    `error_json` LONGTEXT NULL,
    `workflow_id` VARCHAR(191) NULL,
    `workflow_revision` BIGINT NULL,
    PRIMARY KEY (`id`),
    UNIQUE KEY `runs_idempotency` (`idempotency_key`),
    KEY `runs_queue` (`status`, `queued_ms`, `id`),
    KEY `runs_recent` (`created_ms` DESC, `id` DESC),
    KEY `runs_expiry` (`terminal_ms`, `id`),
    KEY `runs_by_workflow` (`workflow_id`, `created_ms` DESC, `id` DESC),
    CONSTRAINT `ck_core_run_graph` CHECK (JSON_VALID(`graph_json`)),
    CONSTRAINT `ck_core_run_profile` CHECK (JSON_VALID(`model_profile_json`)),
    CONSTRAINT `ck_core_run_status` CHECK (`status` IN ('queued','running','waiting_approval','succeeded','failed','cancelled')),
    CONSTRAINT `ck_core_run_seq` CHECK (`last_seq` >= 0),
    CONSTRAINT `ck_core_run_terminal` CHECK ((`status` IN ('succeeded','failed','cancelled')) = (`terminal_ms` IS NOT NULL)),
    CONSTRAINT `ck_core_run_outputs` CHECK (`outputs_json` IS NULL OR JSON_VALID(`outputs_json`)),
    CONSTRAINT `ck_core_run_error` CHECK (`error_json` IS NULL OR JSON_VALID(`error_json`))
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE `run_nodes` (
    `run_id` VARCHAR(191) NOT NULL,
    `node_id` VARCHAR(191) NOT NULL,
    `node_id_raw` LONGTEXT NULL,
    `ordinal` BIGINT NOT NULL,
    `node_type` VARCHAR(64) NOT NULL,
    `status` VARCHAR(24) NOT NULL,
    `input_json` LONGTEXT NULL,
    `output_json` LONGTEXT NULL,
    `note` LONGTEXT NULL,
    `error_json` LONGTEXT NULL,
    `started_ms` BIGINT NULL,
    `ended_ms` BIGINT NULL,
    `node_name` LONGTEXT NOT NULL DEFAULT (''),
    PRIMARY KEY (`run_id`, `node_id`),
    UNIQUE KEY `run_nodes_ordinal` (`run_id`, `ordinal`),
    KEY `run_nodes_by_type_state` (`node_type`, `status`, `run_id`),
    CONSTRAINT `fk_core_node_run` FOREIGN KEY (`run_id`) REFERENCES `runs` (`id`) ON DELETE CASCADE,
    CONSTRAINT `ck_core_node_status` CHECK (`status` IN ('pending','running','waiting_approval','succeeded','skipped','failed','cancelled')),
    CONSTRAINT `ck_core_node_input` CHECK (`input_json` IS NULL OR JSON_VALID(`input_json`)),
    CONSTRAINT `ck_core_node_output` CHECK (`output_json` IS NULL OR JSON_VALID(`output_json`)),
    CONSTRAINT `ck_core_node_error` CHECK (`error_json` IS NULL OR JSON_VALID(`error_json`))
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE `taken_edges` (
    `run_id` VARCHAR(191) NOT NULL,
    `edge_id` VARCHAR(191) NOT NULL,
    `edge_id_raw` LONGTEXT NULL,
    `from_node` VARCHAR(191) NOT NULL,
    `port` LONGTEXT NOT NULL,
    `to_node` VARCHAR(191) NOT NULL,
    `legacy_rowid` BIGINT NULL,
    `source_order` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    PRIMARY KEY (`run_id`, `edge_id`),
    UNIQUE KEY `taken_edges_order` (`source_order`),
    UNIQUE KEY `taken_edges_legacy_rowid` (`legacy_rowid`),
    KEY `taken_edges_run_order` (`run_id`, `source_order`),
    KEY `taken_edges_from` (`run_id`, `from_node`),
    KEY `taken_edges_to` (`run_id`, `to_node`),
    CONSTRAINT `fk_core_taken_from` FOREIGN KEY (`run_id`, `from_node`) REFERENCES `run_nodes` (`run_id`, `node_id`) ON DELETE CASCADE,
    CONSTRAINT `fk_core_taken_to` FOREIGN KEY (`run_id`, `to_node`) REFERENCES `run_nodes` (`run_id`, `node_id`) ON DELETE CASCADE
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE `approvals` (
    `id` VARCHAR(191) NOT NULL,
    `run_id` VARCHAR(191) NOT NULL,
    `node_id` VARCHAR(191) NOT NULL,
    `status` VARCHAR(24) NOT NULL,
    `prompt` LONGTEXT NOT NULL,
    `created_ms` BIGINT NOT NULL,
    `decided_ms` BIGINT NULL,
    `pending_slot` TINYINT GENERATED ALWAYS AS (CASE WHEN `status` = 'pending' THEN 1 ELSE NULL END) VIRTUAL,
    PRIMARY KEY (`id`),
    UNIQUE KEY `approvals_run_node` (`run_id`, `node_id`),
    UNIQUE KEY `one_pending_approval` (`run_id`, `pending_slot`),
    CONSTRAINT `fk_core_approval_node` FOREIGN KEY (`run_id`, `node_id`) REFERENCES `run_nodes` (`run_id`, `node_id`) ON DELETE CASCADE,
    CONSTRAINT `ck_core_approval_status` CHECK (`status` IN ('pending','approved','rejected','cancelled')),
    CONSTRAINT `ck_core_approval_decided` CHECK ((`status` = 'pending') = (`decided_ms` IS NULL))
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE `model_calls` (
    `attempt_id` VARCHAR(191) NOT NULL,
    `run_id` VARCHAR(191) NOT NULL,
    `node_id` VARCHAR(191) NOT NULL,
    `status` VARCHAR(24) NOT NULL,
    `provider_label` LONGTEXT NOT NULL,
    `requested_model` LONGTEXT NOT NULL,
    `request_json` LONGTEXT NOT NULL,
    `returned_model` LONGTEXT NULL,
    `completion_id` LONGTEXT NULL,
    `provider_request_id` LONGTEXT NULL,
    `finish_reason` LONGTEXT NULL,
    `usage_json` LONGTEXT NULL,
    `http_status` BIGINT NULL,
    `intent_ms` BIGINT NOT NULL,
    `finished_ms` BIGINT NULL,
    `service_tier` LONGTEXT NULL,
    `response_text` LONGTEXT NULL,
    PRIMARY KEY (`attempt_id`),
    UNIQUE KEY `model_calls_run_node` (`run_id`, `node_id`),
    CONSTRAINT `fk_core_model_node` FOREIGN KEY (`run_id`, `node_id`) REFERENCES `run_nodes` (`run_id`, `node_id`) ON DELETE CASCADE,
    CONSTRAINT `ck_core_model_status` CHECK (`status` IN ('dispatching','succeeded','failed','unknown')),
    CONSTRAINT `ck_core_model_request` CHECK (JSON_VALID(`request_json`)),
    CONSTRAINT `ck_core_model_usage` CHECK (`usage_json` IS NULL OR JSON_VALID(`usage_json`))
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE `run_events` (
    `run_id` VARCHAR(191) NOT NULL,
    `seq` BIGINT NOT NULL,
    `kind` VARCHAR(96) NOT NULL,
    `node_id` VARCHAR(191) NULL,
    `node_id_raw` LONGTEXT NULL,
    `edge_id` VARCHAR(191) NULL,
    `edge_id_raw` LONGTEXT NULL,
    `payload_json` LONGTEXT NOT NULL,
    `at_ms` BIGINT NOT NULL,
    PRIMARY KEY (`run_id`, `seq`),
    KEY `run_events_by_node` (`run_id`, `node_id`, `seq`),
    KEY `run_events_by_kind` (`run_id`, `kind`, `seq`),
    CONSTRAINT `fk_core_event_run` FOREIGN KEY (`run_id`) REFERENCES `runs` (`id`) ON DELETE CASCADE,
    CONSTRAINT `ck_core_event_seq` CHECK (`seq` > 0),
    CONSTRAINT `ck_core_event_payload` CHECK (JSON_VALID(`payload_json`))
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE `mcp_servers` (
    `id` VARCHAR(191) NOT NULL,
    `name` VARCHAR(100) NOT NULL,
    `endpoint` LONGTEXT NOT NULL,
    `bearer_ref` VARCHAR(191) NULL,
    `tools` LONGTEXT NOT NULL,
    `revision` BIGINT NOT NULL,
    PRIMARY KEY (`id`),
    KEY `mcp_servers_by_name` (`name`, `id`),
    CONSTRAINT `ck_core_mcp_tools` CHECK (JSON_VALID(`tools`))
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE `agents` (
    `id` VARCHAR(191) NOT NULL,
    `workflow_id` VARCHAR(191) NOT NULL,
    `config` LONGTEXT NOT NULL,
    `revision` BIGINT NOT NULL,
    `template_revision` BIGINT NOT NULL,
    `template_graph` LONGTEXT NOT NULL,
    `applied_revision` BIGINT NOT NULL,
    `create_hash` LONGTEXT NOT NULL,
    `updated_ms` BIGINT NOT NULL,
    PRIMARY KEY (`id`),
    UNIQUE KEY `agents_workflow` (`workflow_id`),
    UNIQUE KEY `uq_agents_id_workflow` (`id`, `workflow_id`),
    KEY `agents_recent` (`updated_ms` DESC, `id` ASC),
    CONSTRAINT `fk_core_agent_workflow` FOREIGN KEY (`workflow_id`) REFERENCES `workflows` (`id`)
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE `agent_graph_bases` (
    `workflow_id` VARCHAR(191) NOT NULL,
    `graph_json` LONGTEXT NOT NULL,
    PRIMARY KEY (`workflow_id`),
    CONSTRAINT `fk_core_base_workflow` FOREIGN KEY (`workflow_id`) REFERENCES `workflows` (`id`)
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE `agent_sessions` (
    `id` VARCHAR(191) NOT NULL,
    `agent_id` VARCHAR(191) NOT NULL,
    `opening` LONGTEXT NOT NULL,
    `created_ms` BIGINT NOT NULL,
    PRIMARY KEY (`id`),
    KEY `sessions_by_agent` (`agent_id`, `created_ms` DESC, `id` DESC),
    CONSTRAINT `fk_core_session_agent` FOREIGN KEY (`agent_id`) REFERENCES `agents` (`id`)
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE `agent_turns` (
    `id` VARCHAR(191) NOT NULL,
    `session_id` VARCHAR(191) NOT NULL,
    `run_id` VARCHAR(191) NOT NULL,
    `agent_revision` BIGINT NOT NULL,
    `legacy_rowid` BIGINT NULL,
    `source_order` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    PRIMARY KEY (`id`),
    UNIQUE KEY `turns_by_run` (`run_id`),
    UNIQUE KEY `turns_order` (`source_order`),
    UNIQUE KEY `turns_legacy_rowid` (`legacy_rowid`),
    KEY `turns_by_session` (`session_id`, `source_order`),
    CONSTRAINT `fk_core_turn_session` FOREIGN KEY (`session_id`) REFERENCES `agent_sessions` (`id`),
    CONSTRAINT `fk_core_turn_run` FOREIGN KEY (`run_id`) REFERENCES `runs` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE `agent_scoped_sessions` (
    `scope_key` VARCHAR(191) NOT NULL,
    `vars_json` LONGTEXT NOT NULL,
    PRIMARY KEY (`scope_key`)
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE `functions` (
    `id` VARCHAR(191) NOT NULL,
    `name` VARCHAR(120) NOT NULL,
    `revision` BIGINT NOT NULL,
    `draft` LONGTEXT NOT NULL,
    `latest` BIGINT NOT NULL DEFAULT 0,
    PRIMARY KEY (`id`),
    KEY `functions_by_name` (`name`, `id`)
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE `function_versions` (
    `function_id` VARCHAR(191) NOT NULL,
    `version` BIGINT NOT NULL,
    `content` LONGTEXT NOT NULL,
    `environment` LONGTEXT NOT NULL,
    `published_ms` BIGINT NOT NULL,
    PRIMARY KEY (`function_id`, `version`),
    CONSTRAINT `fk_core_version_function` FOREIGN KEY (`function_id`) REFERENCES `functions` (`id`)
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE `http_asset_heads` (
    `id` VARCHAR(191) NOT NULL,
    `revision` BIGINT NOT NULL,
    `archived` BIGINT NOT NULL DEFAULT 0,
    `legacy_rowid` BIGINT NULL,
    `source_order` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    PRIMARY KEY (`id`),
    UNIQUE KEY `http_heads_order` (`source_order`),
    UNIQUE KEY `http_heads_legacy_rowid` (`legacy_rowid`),
    KEY `http_heads_active_order` (`archived`, `source_order` DESC)
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE `http_asset_credentials` (
    `id` VARCHAR(191) NOT NULL,
    `origin` LONGTEXT NOT NULL,
    `secret_ref` VARCHAR(191) NOT NULL,
    PRIMARY KEY (`id`)
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE `http_asset_versions` (
    `id` VARCHAR(191) NOT NULL,
    `revision` BIGINT NOT NULL,
    `definition` LONGTEXT NOT NULL,
    `credential` VARCHAR(191) NULL,
    PRIMARY KEY (`id`, `revision`),
    KEY `http_versions_credential` (`credential`),
    CONSTRAINT `fk_core_http_head` FOREIGN KEY (`id`) REFERENCES `http_asset_heads` (`id`),
    CONSTRAINT `fk_core_http_credential` FOREIGN KEY (`credential`) REFERENCES `http_asset_credentials` (`id`)
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE `kb_libraries` (
    `id` VARCHAR(191) NOT NULL,
    `name` VARCHAR(120) NOT NULL,
    `revision` BIGINT NOT NULL,
    `updated` BIGINT NOT NULL,
    PRIMARY KEY (`id`),
    KEY `kb_libraries_recent` (`updated` DESC, `id` ASC)
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE `kb_chunks` (
    `id` VARCHAR(191) NOT NULL,
    `library_id` VARCHAR(191) NOT NULL,
    `kind` VARCHAR(32) NOT NULL,
    `source` VARCHAR(240) NOT NULL,
    `sheet` LONGTEXT NOT NULL,
    `line` BIGINT NOT NULL,
    `content` LONGTEXT NOT NULL,
    `revision` BIGINT NOT NULL,
    `active` BIGINT NOT NULL,
    `vector` LONGTEXT NULL,
    `vector_model` LONGTEXT NULL,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uq_chunks_library_id` (`library_id`, `id`),
    KEY `kb_by_library` (`library_id`, `kind`, `source`, `sheet`(64), `line`),
    KEY `kb_chunks_for_recall` (`library_id`, `active`, `id`),
    CONSTRAINT `fk_core_chunk_library` FOREIGN KEY (`library_id`) REFERENCES `kb_libraries` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE `kb_library_tags` (
    `library_id` VARCHAR(191) NOT NULL,
    `tags` LONGTEXT NOT NULL,
    PRIMARY KEY (`library_id`),
    CONSTRAINT `fk_core_tag_library` FOREIGN KEY (`library_id`) REFERENCES `kb_libraries` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB ROW_FORMAT=DYNAMIC DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

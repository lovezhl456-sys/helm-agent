-- Helm 012 · MySQL 8.4 / InnoDB 设计稿。core.sql 建好后在同一隔离库执行。
-- 建库、写入权威与导入账本，以及支撑 011 的资源目录与检索，为新结构。
-- 本文件不含连接信息、既有记录、授权、删库或生产切换命令。

CREATE TABLE helm_schema_history (
    migration_id VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    checksum_sha256 BINARY(32) NOT NULL,
    migration_state ENUM('running','applied','failed') NOT NULL,
    last_verified_step INT UNSIGNED NOT NULL DEFAULT 0,
    started_ms BIGINT NOT NULL,
    finished_ms BIGINT NULL,
    PRIMARY KEY (migration_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE helm_write_authority (
    singleton_id TINYINT UNSIGNED NOT NULL,
    target_generation VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    fence_epoch BIGINT UNSIGNED NOT NULL,
    write_mode ENUM('frozen','serving') NOT NULL,
    owner_id VARCHAR(191) NULL,
    lease_until_ms BIGINT NULL,
    first_business_write_ms BIGINT NULL,
    PRIMARY KEY (singleton_id),
    CONSTRAINT ck_single_authority CHECK (singleton_id=1),
    CONSTRAINT ck_live_authority CHECK (write_mode='frozen' OR (owner_id IS NOT NULL AND lease_until_ms IS NOT NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE helm_import_runs (
    id VARCHAR(191) NOT NULL,
    source_fingerprint BINARY(32) NOT NULL,
    target_generation VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    sqlite_version INT UNSIGNED NOT NULL,
    transform_version VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    import_state ENUM('prepared','loading','reconciling','verified','failed') NOT NULL,
    started_ms BIGINT NOT NULL,
    updated_ms BIGINT NOT NULL,
    verified_ms BIGINT NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uq_import_source_target (source_fingerprint,target_generation)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE helm_import_batches (
    run_id VARCHAR(191) NOT NULL,
    source_table VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    batch_no BIGINT UNSIGNED NOT NULL,
    cursor_before JSON NULL,
    cursor_after JSON NULL,
    row_count BIGINT UNSIGNED NOT NULL,
    source_digest BINARY(32) NOT NULL,
    target_digest BINARY(32) NOT NULL,
    committed_ms BIGINT NOT NULL,
    PRIMARY KEY (run_id,source_table,batch_no),
    CONSTRAINT fk_import_batch_run FOREIGN KEY (run_id) REFERENCES helm_import_runs(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE catalog_tree_versions (
    resource_kind VARCHAR(16) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    tree_revision BIGINT UNSIGNED NOT NULL DEFAULT 1,
    visibility_revision BIGINT UNSIGNED NOT NULL DEFAULT 1,
    PRIMARY KEY (resource_kind),
    CONSTRAINT ck_catalog_tree_kind CHECK (resource_kind IN ('agent','workflow','knowledge','function'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE catalog_categories (
    resource_kind VARCHAR(16) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    id VARCHAR(191) NOT NULL,
    parent_id VARCHAR(191) NULL,
    parent_bucket VARCHAR(191) GENERATED ALWAYS AS (COALESCE(parent_id,'')) STORED,
    display_name VARCHAR(160) NOT NULL,
    name_key VARCHAR(160) NOT NULL,
    revision BIGINT UNSIGNED NOT NULL DEFAULT 1,
    PRIMARY KEY (resource_kind,id),
    UNIQUE KEY uq_catalog_siblings (resource_kind,parent_bucket,name_key),
    KEY ix_catalog_parent (resource_kind,parent_id,name_key),
    KEY ix_catalog_category_name (resource_kind,name_key,id),
    CONSTRAINT fk_category_tree FOREIGN KEY (resource_kind) REFERENCES catalog_tree_versions(resource_kind),
    CONSTRAINT fk_category_parent FOREIGN KEY (resource_kind,parent_id) REFERENCES catalog_categories(resource_kind,id),
    CONSTRAINT ck_category_key CHECK (CHAR_LENGTH(id)>0 AND CHAR_LENGTH(name_key)>0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE catalog_category_paths (
    resource_kind VARCHAR(16) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    ancestor_id VARCHAR(191) NOT NULL,
    descendant_id VARCHAR(191) NOT NULL,
    depth INT UNSIGNED NOT NULL,
    PRIMARY KEY (resource_kind,ancestor_id,descendant_id),
    KEY ix_category_ancestors (resource_kind,descendant_id,depth,ancestor_id),
    CONSTRAINT fk_path_ancestor FOREIGN KEY (resource_kind,ancestor_id) REFERENCES catalog_categories(resource_kind,id),
    CONSTRAINT fk_path_descendant FOREIGN KEY (resource_kind,descendant_id) REFERENCES catalog_categories(resource_kind,id),
    CONSTRAINT ck_path_depth CHECK ((depth=0 AND ancestor_id=descendant_id) OR (depth>0 AND ancestor_id<>descendant_id))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE catalog_resources (
    resource_kind VARCHAR(16) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    resource_id VARCHAR(191) NOT NULL,
    category_id VARCHAR(191) NULL,
    agent_id VARCHAR(191) NULL,
    workflow_id VARCHAR(191) NULL,
    library_id VARCHAR(191) NULL,
    function_id VARCHAR(191) NULL,
    display_name LONGTEXT NOT NULL,
    name_key LONGTEXT NOT NULL,
    updated_ms BIGINT NULL,
    deleted_ms BIGINT NULL,
    PRIMARY KEY (resource_kind,resource_id),
    KEY ix_catalog_category_sort (resource_kind,category_id,deleted_ms,updated_ms,resource_id),
    KEY ix_catalog_all_sort (resource_kind,deleted_ms,updated_ms,resource_id),
    KEY ix_catalog_name (resource_kind,name_key(191),resource_id),
    CONSTRAINT fk_catalog_resource_tree FOREIGN KEY (resource_kind) REFERENCES catalog_tree_versions(resource_kind),
    CONSTRAINT fk_catalog_resource_category FOREIGN KEY (resource_kind,category_id) REFERENCES catalog_categories(resource_kind,id),
    CONSTRAINT fk_catalog_agent FOREIGN KEY (agent_id) REFERENCES agents(id),
    CONSTRAINT fk_catalog_flow FOREIGN KEY (workflow_id) REFERENCES workflows(id),
    CONSTRAINT fk_catalog_library FOREIGN KEY (library_id) REFERENCES kb_libraries(id),
    CONSTRAINT fk_catalog_function FOREIGN KEY (function_id) REFERENCES functions(id),
    CONSTRAINT ck_catalog_owner CHECK (
        (resource_kind='agent' AND agent_id IS NOT NULL AND resource_id=agent_id AND workflow_id IS NULL AND library_id IS NULL AND function_id IS NULL)
        OR (resource_kind='workflow' AND workflow_id IS NOT NULL AND resource_id=workflow_id AND agent_id IS NULL AND library_id IS NULL AND function_id IS NULL)
        OR (resource_kind='knowledge' AND library_id IS NOT NULL AND resource_id=library_id AND agent_id IS NULL AND workflow_id IS NULL AND function_id IS NULL)
        OR (resource_kind='function' AND function_id IS NOT NULL AND resource_id=function_id AND agent_id IS NULL AND workflow_id IS NULL AND library_id IS NULL)
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE catalog_workflow_traits (
    workflow_id VARCHAR(191) NOT NULL,
    owner_agent_id VARCHAR(191) NULL,
    workflow_role ENUM('agent_main','agent_template','business','preprocessor') NOT NULL,
    main_type VARCHAR(16) CHARACTER SET ascii GENERATED ALWAYS AS
        (CASE WHEN workflow_role IN ('agent_main','agent_template') THEN 'agent' ELSE 'ordinary' END) STORED,
    usage_kind VARCHAR(16) CHARACTER SET ascii GENERATED ALWAYS AS
        (CASE WHEN workflow_role='preprocessor' THEN 'general' ELSE 'scenario' END) STORED,
    PRIMARY KEY (workflow_id),
    UNIQUE KEY uq_trait_agent (owner_agent_id),
    KEY ix_workflow_filters (main_type,usage_kind,workflow_id),
    KEY ix_workflow_usage (usage_kind,workflow_id),
    CONSTRAINT fk_trait_workflow FOREIGN KEY (workflow_id) REFERENCES workflows(id),
    CONSTRAINT fk_trait_agent_graph FOREIGN KEY (owner_agent_id,workflow_id) REFERENCES agents(id,workflow_id),
    CONSTRAINT ck_trait_owner CHECK ((workflow_role='agent_main')=(owner_agent_id IS NOT NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE kb_scenes (
    id VARCHAR(191) NOT NULL,
    display_name VARCHAR(160) NOT NULL,
    name_key VARCHAR(160) NOT NULL,
    revision BIGINT UNSIGNED NOT NULL DEFAULT 1,
    PRIMARY KEY (id),
    UNIQUE KEY uq_kb_scene_name (name_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE kb_library_scenes (
    library_id VARCHAR(191) NOT NULL,
    scene_id VARCHAR(191) NOT NULL,
    PRIMARY KEY (library_id,scene_id),
    KEY ix_scene_libraries (scene_id,library_id),
    CONSTRAINT fk_lib_scene_library FOREIGN KEY (library_id) REFERENCES kb_libraries(id),
    CONSTRAINT fk_lib_scene_scene FOREIGN KEY (scene_id) REFERENCES kb_scenes(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE kb_tag_dictionary (
    id VARCHAR(191) NOT NULL,
    tag_value VARCHAR(191) NOT NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uq_kb_tag_value (tag_value)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE kb_library_tag_links (
    library_id VARCHAR(191) NOT NULL,
    tag_id VARCHAR(191) NOT NULL,
    PRIMARY KEY (library_id,tag_id),
    KEY ix_tag_libraries (tag_id,library_id),
    CONSTRAINT fk_library_tag_library FOREIGN KEY (library_id) REFERENCES kb_libraries(id),
    CONSTRAINT fk_library_tag_tag FOREIGN KEY (tag_id) REFERENCES kb_tag_dictionary(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE kb_chunk_tag_links (
    chunk_id VARCHAR(191) NOT NULL,
    tag_id VARCHAR(191) NOT NULL,
    PRIMARY KEY (chunk_id,tag_id),
    KEY ix_tag_chunks (tag_id,chunk_id),
    CONSTRAINT fk_chunk_tag_chunk FOREIGN KEY (chunk_id) REFERENCES kb_chunks(id),
    CONSTRAINT fk_chunk_tag_tag FOREIGN KEY (tag_id) REFERENCES kb_tag_dictionary(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE kb_chunk_catalog (
    chunk_id VARCHAR(191) NOT NULL,
    library_id VARCHAR(191) NOT NULL,
    content_kind VARCHAR(24) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    active TINYINT UNSIGNED NOT NULL,
    source_text TEXT NOT NULL,
    source_digest BINARY(32) NOT NULL,
    display_title TEXT NOT NULL,
    search_text LONGTEXT NOT NULL,
    revision BIGINT NOT NULL,
    PRIMARY KEY (chunk_id),
    KEY ix_kb_page (library_id,chunk_id),
    KEY ix_kb_scope (library_id,active,content_kind,chunk_id),
    KEY ix_kb_source (library_id,source_digest,chunk_id),
    FULLTEXT KEY ft_kb_text (search_text) WITH PARSER ngram,
    CONSTRAINT fk_kb_listing_source FOREIGN KEY (library_id,chunk_id) REFERENCES kb_chunks(library_id,id),
    CONSTRAINT ck_kb_listing_active CHECK (active IN (0,1))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE catalog_query_sets (
    id VARCHAR(191) NOT NULL,
    principal_scope_hash BINARY(32) NOT NULL,
    query_hash BINARY(32) NOT NULL,
    query_scope VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    library_id VARCHAR(191) NULL,
    visibility_revision BIGINT UNSIGNED NOT NULL,
    result_count BIGINT UNSIGNED NOT NULL,
    created_ms BIGINT NOT NULL,
    expires_ms BIGINT NOT NULL,
    PRIMARY KEY (id),
    KEY ix_query_expiry (expires_ms),
    KEY ix_query_owner (principal_scope_hash,query_hash,expires_ms)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE catalog_query_items (
    query_id VARCHAR(191) NOT NULL,
    ordinal BIGINT UNSIGNED NOT NULL,
    object_id VARCHAR(191) NOT NULL,
    PRIMARY KEY (query_id,ordinal),
    UNIQUE KEY uq_query_object (query_id,object_id),
    CONSTRAINT fk_query_item_set FOREIGN KEY (query_id) REFERENCES catalog_query_sets(id) ON DELETE CASCADE,
    CONSTRAINT ck_query_ordinal CHECK (ordinal>0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

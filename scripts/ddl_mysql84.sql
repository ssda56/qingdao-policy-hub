-- Reference MySQL 8.4 LTS DDL for qingdao-policy-hub (7 core tables)
-- Authoritative schema migrations are managed by Alembic (`alembic/`).

CREATE TABLE IF NOT EXISTS policy_sources (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    source_key VARCHAR(64) NOT NULL UNIQUE,
    name VARCHAR(128) NOT NULL,
    base_url TEXT NOT NULL,
    list_selector VARCHAR(255) NOT NULL,
    title_selector VARCHAR(255) NULL,
    date_selector VARCHAR(255) NULL,
    category_hint VARCHAR(32) NOT NULL DEFAULT 'employment',
    is_enabled TINYINT(1) NOT NULL DEFAULT 1,
    consecutive_failures INT UNSIGNED NOT NULL DEFAULT 0,
    last_success_at DATETIME NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_sources_enabled (is_enabled)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS policies (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    source_id BIGINT UNSIGNED NOT NULL,
    url_hash CHAR(32) NOT NULL UNIQUE,
    dedup_key VARCHAR(128) NOT NULL,
    title TEXT NOT NULL,
    original_url TEXT NOT NULL,
    content_type VARCHAR(20) NOT NULL DEFAULT 'TEXT',
    media_urls JSON NOT NULL,
    raw_content MEDIUMTEXT NOT NULL,
    content_hash CHAR(64) NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'DISCOVERED',
    published_at DATETIME NULL,
    deadline_at DATETIME NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT fk_policies_source FOREIGN KEY (source_id) REFERENCES policy_sources(id),
    INDEX idx_policies_dedup (dedup_key),
    INDEX idx_policies_status_pub (status, published_at DESC)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS policy_ai_interpretations (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    policy_id BIGINT UNSIGNED NOT NULL,
    is_active TINYINT(1) NOT NULL DEFAULT 1,
    model_name VARCHAR(64) NOT NULL,
    prompt_version VARCHAR(32) NOT NULL DEFAULT 'v1',
    category VARCHAR(32) NOT NULL,
    one_line_summary TEXT NOT NULL,
    benefits TEXT NOT NULL,
    hard_requirements JSON NOT NULL,
    apply_process TEXT NOT NULL,
    precautions JSON NOT NULL,
    min_education_rank TINYINT UNSIGNED NULL,
    max_graduation_years TINYINT UNSIGNED NULL,
    allowed_statuses JSON NOT NULL,
    min_ss_months TINYINT UNSIGNED NOT NULL DEFAULT 0,
    req_hukou TINYINT(1) NOT NULL DEFAULT 0,
    req_no_housing TINYINT(1) NOT NULL DEFAULT 0,
    max_age TINYINT UNSIGNED NULL,
    confidence_score FLOAT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_interp_policy FOREIGN KEY (policy_id) REFERENCES policies(id) ON DELETE CASCADE,
    INDEX idx_interp_policy_active (policy_id, is_active),
    INDEX idx_interp_cat_edu (category, min_education_rank)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS policy_audit_logs (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    policy_id BIGINT UNSIGNED NOT NULL,
    reviewer VARCHAR(64) NOT NULL,
    action VARCHAR(32) NOT NULL,
    from_status VARCHAR(24) NOT NULL,
    to_status VARCHAR(24) NOT NULL,
    comment TEXT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_audit_policy FOREIGN KEY (policy_id) REFERENCES policies(id) ON DELETE CASCADE,
    INDEX idx_audit_policy_time (policy_id, created_at DESC)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS email_subscriptions (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    email VARCHAR(255) NOT NULL UNIQUE,
    categories JSON NOT NULL,
    unsubscribe_token CHAR(64) NOT NULL UNIQUE,
    is_active TINYINT(1) NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS email_dispatch_logs (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    policy_id BIGINT UNSIGNED NOT NULL,
    subscription_id BIGINT UNSIGNED NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
    attempts TINYINT UNSIGNED NOT NULL DEFAULT 0,
    last_error TEXT NULL,
    next_retry_at DATETIME NULL,
    sent_at DATETIME NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_dispatch_policy FOREIGN KEY (policy_id) REFERENCES policies(id) ON DELETE CASCADE,
    CONSTRAINT fk_dispatch_sub FOREIGN KEY (subscription_id) REFERENCES email_subscriptions(id) ON DELETE CASCADE,
    UNIQUE KEY uq_dispatch_policy_sub (policy_id, subscription_id),
    INDEX idx_dispatch_status_retry (status, next_retry_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS collector_runs (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    source_id BIGINT UNSIGNED NOT NULL,
    status VARCHAR(20) NOT NULL,
    fetched_count INT UNSIGNED NOT NULL DEFAULT 0,
    new_count INT UNSIGNED NOT NULL DEFAULT 0,
    vlm_triggered_count INT UNSIGNED NOT NULL DEFAULT 0,
    duration_ms INT UNSIGNED NOT NULL DEFAULT 0,
    error_message TEXT NULL,
    started_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_runs_source FOREIGN KEY (source_id) REFERENCES policy_sources(id) ON DELETE CASCADE,
    INDEX idx_runs_source_time (source_id, started_at DESC)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

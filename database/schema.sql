-- MySQL 8.4, four tables. All timestamps are UTC, except issue_date (configured local day).
CREATE TABLE IF NOT EXISTS articles (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    url_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
    url TEXT NOT NULL,
    source VARCHAR(190) NOT NULL,
    title VARCHAR(500) NOT NULL,
    excerpt TEXT NOT NULL,
    published_at DATETIME NOT NULL,
    collected_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_articles_published (published_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS newspapers (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    issue_date DATE NOT NULL UNIQUE,
    issue_key CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
    subject VARCHAR(255) NOT NULL,
    html_content MEDIUMTEXT NOT NULL,
    text_content MEDIUMTEXT NOT NULL,
    story_count INT UNSIGNED NOT NULL,
    generated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS newspaper_articles (
    newspaper_id BIGINT UNSIGNED NOT NULL,
    article_id BIGINT UNSIGNED NOT NULL,
    story_number INT UNSIGNED NOT NULL,
    category VARCHAR(100) NOT NULL,
    headline VARCHAR(160) NOT NULL,
    summary TEXT NOT NULL,
    why_it_matters TEXT NOT NULL,
    importance_score TINYINT UNSIGNED NOT NULL,
    PRIMARY KEY (newspaper_id, article_id),
    INDEX idx_newspaper_articles_article (article_id),
    CONSTRAINT fk_na_newspaper FOREIGN KEY (newspaper_id) REFERENCES newspapers(id) ON DELETE CASCADE,
    CONSTRAINT fk_na_article FOREIGN KEY (article_id) REFERENCES articles(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS email_deliveries (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    newspaper_id BIGINT UNSIGNED NOT NULL,
    recipient VARCHAR(320) NOT NULL,
    sender VARCHAR(320) NOT NULL,
    idempotency_key CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
    status ENUM('pending', 'accepted', 'failed', 'review_required') NOT NULL DEFAULT 'pending',
    attempts INT UNSIGNED NOT NULL DEFAULT 0,
    provider_message_id VARCHAR(255),
    first_attempt_at DATETIME,
    last_attempt_at DATETIME,
    accepted_at DATETIME,
    last_error VARCHAR(255),
    UNIQUE KEY uq_newspaper_recipient (newspaper_id, recipient),
    INDEX idx_delivery_status (status, accepted_at),
    CONSTRAINT fk_delivery_newspaper FOREIGN KEY (newspaper_id) REFERENCES newspapers(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

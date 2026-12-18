-- MySQL 8.0.23+ or MariaDB 11.8+. Select an empty, dedicated database before running.
-- This creates tables only; it does not migrate any data.
CREATE TABLE access_blocks (
    subject VARCHAR(255) PRIMARY KEY,
    blocked BIGINT NOT NULL,
    version BIGINT NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE audit (
    at LONGTEXT, actor LONGTEXT, action LONGTEXT, detail LONGTEXT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE login_codes (
    id VARCHAR(255) PRIMARY KEY, email LONGTEXT, employee_id LONGTEXT, digest LONGTEXT,
    expires DOUBLE, attempts BIGINT DEFAULT 0, consumed BIGINT DEFAULT 0, owner LONGTEXT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE login_requests (
    email_hash LONGTEXT, ip_hash LONGTEXT, at DOUBLE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE notification_deliveries (
    job_id VARCHAR(255), recipient_key VARCHAR(255), email LONGTEXT, status LONGTEXT,
    error_code LONGTEXT, updated_at LONGTEXT, PRIMARY KEY (job_id, recipient_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE notification_jobs (
    id VARCHAR(255) PRIMARY KEY, sale_id LONGTEXT, kind LONGTEXT, actor LONGTEXT,
    created_at LONGTEXT, updated_at LONGTEXT, status LONGTEXT, payload LONGTEXT, result LONGTEXT,
    rowid BIGINT NOT NULL AUTO_INCREMENT INVISIBLE UNIQUE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE orders (
    id VARCHAR(255) PRIMARY KEY, employee VARCHAR(255), campaign VARCHAR(255), total BIGINT,
    payload LONGTEXT, sync_status VARCHAR(255) DEFAULT 'pending',
    rowid BIGINT NOT NULL AUTO_INCREMENT INVISIBLE UNIQUE,
    UNIQUE (employee, campaign, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE order_requests (
    id VARCHAR(255) PRIMARY KEY, employee LONGTEXT, campaign LONGTEXT, payload LONGTEXT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE pickup_response_tokens (
    id VARCHAR(255) PRIMARY KEY, order_id LONGTEXT, subject LONGTEXT, email LONGTEXT,
    bamboo_id LONGTEXT, expires DOUBLE, used_at LONGTEXT, answer LONGTEXT, revoked BIGINT DEFAULT 0
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE products (
    sku VARCHAR(255) PRIMARY KEY, payload LONGTEXT, deleted BIGINT DEFAULT 0
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE sales (
    id VARCHAR(255) PRIMARY KEY, payload LONGTEXT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE settings (
    `key` VARCHAR(255) PRIMARY KEY, value LONGTEXT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

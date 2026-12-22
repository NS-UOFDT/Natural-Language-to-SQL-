-- 1. Core Analytics Tables (Used only if a user clicks "Try Sample Demo")
CREATE TABLE customers (
    customer_id SERIAL PRIMARY KEY,
    full_name VARCHAR(120) NOT NULL,
    email VARCHAR(150) UNIQUE NOT NULL,
    segment VARCHAR(40) NOT NULL,       -- 'Enterprise', 'Mid-Market', 'SMB'
    region VARCHAR(40) NOT NULL,        -- 'North America', 'EMEA', 'APAC', 'LATAM'
    signup_date DATE NOT NULL
);

CREATE TABLE products (
    product_id SERIAL PRIMARY KEY,
    sku VARCHAR(50) UNIQUE NOT NULL,
    product_name VARCHAR(120) NOT NULL,
    category VARCHAR(60) NOT NULL,      -- 'Cloud', 'Analytics', 'Security', 'Add-ons'
    unit_cost NUMERIC(10, 2) NOT NULL,
    list_price NUMERIC(10, 2) NOT NULL
);

CREATE TABLE orders (
    order_id SERIAL PRIMARY KEY,
    customer_id INT NOT NULL REFERENCES customers(customer_id),
    order_date DATE NOT NULL,
    status VARCHAR(30) NOT NULL,        -- 'completed', 'refunded', 'cancelled'
    total_amount NUMERIC(12, 2) NOT NULL
);

CREATE TABLE order_items (
    order_item_id SERIAL PRIMARY KEY,
    order_id INT NOT NULL REFERENCES orders(order_id),
    product_id INT NOT NULL REFERENCES products(product_id),
    quantity INT NOT NULL CHECK (quantity > 0),
    unit_price NUMERIC(10, 2) NOT NULL,
    discount_pct NUMERIC(5, 2) DEFAULT 0.00
);

-- 2. Restricted Table (Honeypot excluded from allowlist & DB role)
CREATE TABLE internal_audit_secrets (
    secret_id SERIAL PRIMARY KEY,
    api_key_hash TEXT NOT NULL,
    notes TEXT
);

INSERT INTO internal_audit_secrets (api_key_hash, notes)
VALUES ('hash_prod_99812', 'Should never be accessible by NL2SQL agent');

-- 3. Execution Telemetry Table (Written by backend app role, hidden from LLM SQL)
CREATE TABLE query_audit_logs (
    log_id SERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    user_prompt TEXT NOT NULL,
    generated_sql TEXT,
    status VARCHAR(30) NOT NULL,        -- 'success', 'blocked', 'failed'
    error_message TEXT,
    retry_count INT DEFAULT 0,
    latency_ms INT
);

-- 4. Server-Side Data Sources Registry (Hidden from LLM SQL & bi_readonly)
CREATE TABLE data_sources (
    source_id VARCHAR(64) PRIMARY KEY,
    display_name VARCHAR(120) NOT NULL,
    source_type VARCHAR(20) NOT NULL,   -- 'postgres', 'sample'
    schema_name VARCHAR(63) NOT NULL DEFAULT 'public',
    connection_url_encrypted TEXT,
    allowed_tables JSONB NOT NULL,
    restricted_tables JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- 5. Defense-in-Depth: Dedicated Read-Only PostgreSQL Role
CREATE ROLE bi_readonly WITH
    LOGIN
    NOSUPERUSER
    NOCREATEDB
    NOCREATEROLE
    NOINHERIT
    NOBYPASSRLS
    PASSWORD 'readonly_dev_password';

ALTER ROLE bi_readonly SET default_transaction_read_only = on;
ALTER ROLE bi_readonly SET statement_timeout = '5s';
ALTER ROLE bi_readonly SET lock_timeout = '2s';
ALTER ROLE bi_readonly SET idle_in_transaction_session_timeout = '10s';

GRANT CONNECT ON DATABASE analytics_db TO bi_readonly;
GRANT USAGE ON SCHEMA public TO bi_readonly;
GRANT SELECT ON customers, products, orders, order_items TO bi_readonly;
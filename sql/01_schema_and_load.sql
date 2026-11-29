-- =============================================================================
-- 01_schema_and_load.sql  (PostgreSQL 13+)
-- Source is staged as TEXT because it contains bad types on purpose; casting
-- happens in the reconciliation step with explicit, safe conversions.
-- Run psql from the repository root so the relative \copy paths resolve.
-- =============================================================================
DROP SCHEMA IF EXISTS dq CASCADE;
CREATE SCHEMA dq;
SET search_path TO dq;

CREATE TABLE stg_source_orders (
    order_line_id TEXT, order_id TEXT, batch_id TEXT, order_date TEXT, customer_id TEXT,
    store_id TEXT, country TEXT, category TEXT, sku TEXT, quantity TEXT, unit_price TEXT,
    discount_pct TEXT, payment_method TEXT, order_status TEXT, email TEXT, line_total TEXT
);

CREATE TABLE tgt_orders (
    order_line_id BIGINT, order_id BIGINT, batch_id INTEGER, order_date TEXT, customer_id TEXT,
    store_id TEXT, country TEXT, category TEXT, sku TEXT, quantity TEXT, unit_price TEXT,
    discount_pct TEXT, payment_method TEXT, order_status TEXT, email TEXT, net_amount NUMERIC(12,2)
);

\copy stg_source_orders FROM 'data/raw/source_orders.csv' WITH (FORMAT csv, HEADER true)
\copy tgt_orders FROM 'data/raw/target_orders.csv' WITH (FORMAT csv, HEADER true)

-- Typed, de-duplicated view of the source (first occurrence of each line wins)
CREATE VIEW src_orders AS
SELECT DISTINCT ON (order_line_id::BIGINT)
       order_line_id::BIGINT AS order_line_id,
       batch_id::INTEGER     AS batch_id,
       sku,
       UPPER(order_status)   AS order_status,
       CASE WHEN line_total ~ '^-?[0-9]+(\.[0-9]+)?$' THEN line_total::NUMERIC(12,2) END AS line_total
FROM stg_source_orders
ORDER BY order_line_id::BIGINT;

CREATE INDEX ix_tgt_line ON tgt_orders (order_line_id);

CREATE TABLE discrepancy_log (
    discrepancy_id   BIGSERIAL PRIMARY KEY,
    batch_id         INTEGER,
    order_line_id    BIGINT,
    discrepancy_type TEXT NOT NULL,
    severity         TEXT NOT NULL CHECK (severity IN ('Critical', 'Major', 'Minor')),
    severity_rank    SMALLINT NOT NULL,
    source_value     TEXT,
    target_value     TEXT,
    amount_impact    NUMERIC(12,2),
    logged_at        TIMESTAMP NOT NULL DEFAULT now()
);

SELECT 'stg_source_orders' AS tbl, COUNT(*) FROM stg_source_orders
UNION ALL SELECT 'src_orders (deduped)', COUNT(*) FROM src_orders
UNION ALL SELECT 'tgt_orders', COUNT(*) FROM tgt_orders;

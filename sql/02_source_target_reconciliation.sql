-- =============================================================================
-- 02_source_target_reconciliation.sql
--
-- Compares the de-duplicated source with the warehouse target and logs every
-- discrepancy with a severity:
--
--   Critical  MISSING_IN_TARGET     line in source never reached the warehouse
--   Critical  AMOUNT_MISMATCH       |difference| > $1.00  (money is wrong)
--   Major     AMOUNT_MISMATCH       $0.02 – $1.00
--   Major     UNEXPECTED_IN_TARGET  line in warehouse with no source record
--   Major     STATUS_MISMATCH       status changed during load
--   Minor     ROUNDING_DIFF         exactly one cent off
--   Minor     SKU_TRUNCATED         SKU cut short by a column-length limit
-- =============================================================================
SET search_path TO dq;
TRUNCATE discrepancy_log;

-- 1. rows that didn't make it
INSERT INTO discrepancy_log (batch_id, order_line_id, discrepancy_type, severity, severity_rank,
                             source_value, amount_impact)
SELECT s.batch_id, s.order_line_id, 'MISSING_IN_TARGET', 'Critical', 1,
       s.line_total::TEXT, s.line_total
FROM src_orders s
LEFT JOIN tgt_orders t ON t.order_line_id = s.order_line_id
WHERE t.order_line_id IS NULL;

-- 2. rows that shouldn't be there
INSERT INTO discrepancy_log (batch_id, order_line_id, discrepancy_type, severity, severity_rank,
                             target_value, amount_impact)
SELECT t.batch_id, t.order_line_id, 'UNEXPECTED_IN_TARGET', 'Major', 2,
       t.net_amount::TEXT, t.net_amount
FROM tgt_orders t
LEFT JOIN src_orders s ON s.order_line_id = t.order_line_id
WHERE s.order_line_id IS NULL;

-- 3. field-level comparison on matched rows
WITH matched AS (
    SELECT s.batch_id, s.order_line_id,
           s.line_total, t.net_amount,
           t.net_amount - s.line_total     AS diff,
           s.order_status AS src_status, UPPER(t.order_status) AS tgt_status,
           s.sku AS src_sku, t.sku AS tgt_sku
    FROM src_orders s
    JOIN tgt_orders t ON t.order_line_id = s.order_line_id
)
INSERT INTO discrepancy_log (batch_id, order_line_id, discrepancy_type, severity, severity_rank,
                             source_value, target_value, amount_impact)
SELECT batch_id, order_line_id,
       CASE WHEN ABS(diff) = 0.01 THEN 'ROUNDING_DIFF' ELSE 'AMOUNT_MISMATCH' END,
       CASE WHEN ABS(diff) > 1.00 THEN 'Critical'
            WHEN ABS(diff) > 0.01 THEN 'Major'
            ELSE 'Minor' END,
       CASE WHEN ABS(diff) > 1.00 THEN 1 WHEN ABS(diff) > 0.01 THEN 2 ELSE 3 END,
       line_total::TEXT, net_amount::TEXT, diff
FROM matched
WHERE diff <> 0
UNION ALL
SELECT batch_id, order_line_id, 'STATUS_MISMATCH', 'Major', 2, src_status, tgt_status, NULL
FROM matched
WHERE src_status <> tgt_status
UNION ALL
SELECT batch_id, order_line_id, 'SKU_TRUNCATED', 'Minor', 3, src_sku, tgt_sku, NULL
FROM matched
WHERE src_sku <> tgt_sku AND src_sku LIKE tgt_sku || '%';

-- ---------------------------------------------------------------- reporting
CREATE OR REPLACE VIEW vw_recon_by_batch AS
SELECT batch_id,
       COUNT(*)                                          AS discrepancies,
       COUNT(*) FILTER (WHERE severity = 'Critical')     AS critical,
       COUNT(*) FILTER (WHERE severity = 'Major')        AS major,
       COUNT(*) FILTER (WHERE severity = 'Minor')        AS minor,
       SUM(ABS(amount_impact))                           AS abs_amount_impact
FROM discrepancy_log
GROUP BY batch_id;

-- control totals: row counts and amounts per batch, source vs target
CREATE OR REPLACE VIEW vw_control_totals AS
SELECT COALESCE(s.batch_id, t.batch_id) AS batch_id,
       s.src_rows, t.tgt_rows, t.tgt_rows - s.src_rows AS row_diff,
       s.src_amount, t.tgt_amount, t.tgt_amount - s.src_amount AS amount_diff
FROM (SELECT batch_id, COUNT(*) AS src_rows, SUM(line_total) AS src_amount FROM src_orders GROUP BY batch_id) s
FULL JOIN (SELECT batch_id, COUNT(*) AS tgt_rows, SUM(net_amount) AS tgt_amount FROM tgt_orders GROUP BY batch_id) t
  ON t.batch_id = s.batch_id;

-- ranked worklist: what to fix first
CREATE OR REPLACE VIEW vw_discrepancy_worklist AS
SELECT RANK() OVER (ORDER BY severity_rank, ABS(COALESCE(amount_impact, 0)) DESC) AS fix_priority,
       *
FROM discrepancy_log;

-- results
SELECT discrepancy_type, severity, COUNT(*) AS rows, SUM(ABS(amount_impact)) AS abs_amount
FROM discrepancy_log GROUP BY 1, 2 ORDER BY MIN(severity_rank), rows DESC;

SELECT * FROM vw_control_totals ORDER BY batch_id;

\copy (SELECT * FROM vw_recon_by_batch ORDER BY batch_id) TO 'data/processed/recon_by_batch.csv' WITH (FORMAT csv, HEADER true)
\copy (SELECT * FROM vw_control_totals ORDER BY batch_id) TO 'data/processed/control_totals.csv' WITH (FORMAT csv, HEADER true)
\copy (SELECT fix_priority, discrepancy_id, batch_id, order_line_id, discrepancy_type, severity, source_value, target_value, amount_impact FROM vw_discrepancy_worklist ORDER BY fix_priority) TO 'data/processed/discrepancy_log.csv' WITH (FORMAT csv, HEADER true)

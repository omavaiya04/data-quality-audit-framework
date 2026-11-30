#!/usr/bin/env bash
# Runs the framework end to end.
# Requires: Python 3.10+, PostgreSQL 13+ with psql on PATH.
#
#   ./run_pipeline.sh                # uses database "dq" on localhost
#   PGDATABASE=mydb ./run_pipeline.sh
set -euo pipefail
cd "$(dirname "$0")"

DB="${PGDATABASE:-dq}"

echo "[1/7] Generating synthetic source and target data"
python src/generate_data.py

echo "[2/7] Row-level validation (rules in config/validation_rules.json)"
python src/validator.py

echo "[3/7] Scoring the rules against the answer key"
python src/evaluate_rules.py > /dev/null
echo "  -> reports/rule_evaluation.md"

echo "[4/7] SQL source-to-target reconciliation"
createdb "$DB" 2>/dev/null || true
psql -d "$DB" -v ON_ERROR_STOP=1 -q -f sql/01_schema_and_load.sql
psql -d "$DB" -v ON_ERROR_STOP=1 -q -f sql/02_source_target_reconciliation.sql

echo "[5/7] Unit tests"
python -m pytest -q tests --junitxml=qa/test_results.xml

echo "[6/7] Power BI model files + chart"
python src/export_powerbi.py

echo "[7/7] Excel QA register"
python src/qa_register.py

echo "Done. See qa/QA_Register.xlsx, reports/rule_evaluation.md, and refresh powerbi/data_quality_audit.pbix"

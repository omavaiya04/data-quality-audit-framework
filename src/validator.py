"""
Rule-driven row-level validation engine.

Rules live in config/validation_rules.json, not in code. Each rule names a
column, a check type, a severity and a data-quality dimension. Adding a new
rule usually means adding one line of JSON.

For every rule and every batch the engine records rows checked, rows failed,
pass rate, and PASS/FAIL against the severity's threshold. Every failing row
goes to a defect log so any number in the report can be traced back to the
exact records behind it.

Quality score (per batch) = % of rows that pass every Critical and Major rule.
Minor rules are reported but don't lower the score.

Outputs (data/processed/):
  rule_results.csv     one row per batch x rule
  batch_scorecard.csv  one row per batch: score, dimension scores, sign-off
  defect_log.csv       one row per failing row x rule

Usage:
    python src/validator.py
    python src/validator.py --input data/raw/source_orders.csv --rules config/validation_rules.json
"""

import argparse
import json
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


# ------------------------------------------------------------------ checks
# Each check takes (column Series, params, full DataFrame, config) and returns
# a boolean Series that is True where the row FAILS.

def check_not_null(s, p, df, cfg):
    return s.isna() | (s.astype(str).str.strip() == "")


def check_unique(s, p, df, cfg):
    # first occurrence passes, every repeat fails
    return s.duplicated(keep="first") & s.notna()


def check_numeric(s, p, df, cfg):
    return pd.to_numeric(s, errors="coerce").isna() & s.notna()


def check_range(s, p, df, cfg):
    v = pd.to_numeric(s, errors="coerce")
    # values that aren't numbers are R005's job, not this rule's
    return v.notna() & ((v < p["min"]) | (v > p["max"]))


def check_date_format(s, p, df, cfg):
    parsed = pd.to_datetime(s, format=p["format"], errors="coerce")
    return parsed.isna() & s.notna()


def check_not_future(s, p, df, cfg):
    parsed = pd.to_datetime(s, format="%Y-%m-%d", errors="coerce")
    return parsed > pd.Timestamp(cfg["reference_date"])


def check_allowed_values(s, p, df, cfg):
    return s.notna() & ~s.isin(p["values"])


def check_regex(s, p, df, cfg):
    return s.notna() & ~s.astype(str).str.match(p["pattern"])


def check_line_total(s, p, df, cfg):
    q = pd.to_numeric(df["quantity"], errors="coerce")
    price = pd.to_numeric(df["unit_price"], errors="coerce")
    disc = pd.to_numeric(df["discount_pct"], errors="coerce")
    expected = (q * price * (1 - disc)).round(2)
    actual = pd.to_numeric(s, errors="coerce")
    comparable = expected.notna() & actual.notna()
    return comparable & ((expected - actual).abs() > p["tolerance"])


def check_integer(s, p, df, cfg):
    # 2.0 is fine, 24.37 is not; text is R005's job
    v = pd.to_numeric(s, errors="coerce")
    return v.notna() & (v != v.round())


def check_referential(s, p, df, cfg):
    """Value must exist in a dimension table (e.g. every store_id is a real store)."""
    dim = pd.read_csv(ROOT / p["file"], dtype=str)[p["key"]]
    return s.notna() & ~s.isin(set(dim))


def check_group_outlier(s, p, df, cfg):
    """Robust z-score within each group (median and MAD of log values).
    Statistical, so it flags rows for review: a real $899 TV and a $89.90
    cable keyed as $899 can look the same."""
    v = pd.to_numeric(s, errors="coerce")
    lv = np.log(v.where(v > 0))
    g = df[p["group"]]
    med = lv.groupby(g).transform("median")
    mad = (lv - med).abs().groupby(g).transform("median")
    z = 0.6745 * (lv - med) / mad.replace(0, np.nan)
    return z.abs() > p["threshold"]


def check_date_in_batch_window(s, p, df, cfg):
    """A valid, non-future date must fall inside its batch's week."""
    d = pd.to_datetime(s, format="%Y-%m-%d", errors="coerce")
    start = pd.Timestamp(p["first_batch_start"]) + pd.to_timedelta(
        (df[cfg["batch_column"]].astype(int) - 1) * p["days_per_batch"], unit="D")
    end = start + pd.Timedelta(days=p["days_per_batch"])
    checkable = d.notna() & (d <= pd.Timestamp(cfg["reference_date"]))
    return checkable & ((d < start) | (d >= end))


def _levenshtein(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def check_domain_typo(s, p, df, cfg):
    """Domain is not a known one but is 1-2 edits away from one (gmial.com).
    Unknown domains that are not near a known one are allowed."""
    known = set(p["known_domains"])
    dom = s.astype(str).str.split("@").str[-1].str.lower()
    verdict = {d: d not in known and min(_levenshtein(d, k) for k in known) <= p["max_distance"]
               for d in dom.dropna().unique()}
    return s.notna() & dom.map(verdict).fillna(False).astype(bool)


def check_duplicate_business_key(s, p, df, cfg):
    """Same line exported again under a NEW key. Exact repeats of the key are
    R002's job, so only the first copy of each key takes part here."""
    first_of_key = ~s.duplicated(keep="first")
    cols = df[p["columns"]].fillna("").astype(str)
    k = cols.iloc[:, 0].str.cat([cols[c] for c in cols.columns[1:]], sep="|")
    dup = k[first_of_key].duplicated(keep="first")
    return dup.reindex(s.index, fill_value=False)


CHECKS = {
    "not_null": check_not_null,
    "unique": check_unique,
    "numeric": check_numeric,
    "range": check_range,
    "date_format": check_date_format,
    "not_future": check_not_future,
    "allowed_values": check_allowed_values,
    "regex": check_regex,
    "line_total": check_line_total,
    "integer": check_integer,
    "referential": check_referential,
    "group_outlier": check_group_outlier,
    "date_in_batch_window": check_date_in_batch_window,
    "domain_typo": check_domain_typo,
    "duplicate_business_key": check_duplicate_business_key,
}


# ------------------------------------------------------------------ engine
def run_rules(df: pd.DataFrame, cfg: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (failure matrix: rows x rule_id booleans, defect log)."""
    key, batch = cfg["key_column"], cfg["batch_column"]
    fails = {}
    logs = []
    for rule in cfg["rules"]:
        fn = CHECKS[rule["check"]]
        mask = fn(df[rule["column"]], rule.get("params", {}), df, cfg).fillna(False).astype(bool)
        fails[rule["rule_id"]] = mask
        if mask.any():
            logs.append(pd.DataFrame({
                "batch_id": df.loc[mask, batch].values,
                "record_key": df.loc[mask, key].values,
                "rule_id": rule["rule_id"],
                "column": rule["column"],
                "check": rule["check"],
                "severity": rule["severity"],
                "dimension": rule["dimension"],
                "bad_value": df.loc[mask, rule["column"]].astype(str).values,
            }))
    matrix = pd.DataFrame(fails, index=df.index)
    log = pd.concat(logs, ignore_index=True) if logs else pd.DataFrame()
    return matrix, log


def summarize(df, matrix, cfg, run_id):
    batch = df[cfg["batch_column"]]
    rules = pd.DataFrame(cfg["rules"])
    thr = cfg["severity_thresholds"]

    # per batch x rule
    rows = []
    for b, idx in batch.groupby(batch).groups.items():
        n = len(idx)
        for _, r in rules.iterrows():
            failed = int(matrix.loc[idx, r.rule_id].sum())
            pass_rate = 100 * (n - failed) / n
            rows.append({
                "run_id": run_id, "batch_id": b, "rule_id": r.rule_id, "column": r.column,
                "check": r.check, "severity": r.severity, "dimension": r.dimension,
                "description": r.description, "rows_checked": n, "rows_failed": failed,
                "pass_rate_pct": round(pass_rate, 3), "threshold_pct": thr[r.severity],
                "status": "PASS" if pass_rate >= thr[r.severity] else "FAIL",
            })
    rule_results = pd.DataFrame(rows)

    # per batch scorecard
    blocking = rules[rules.severity.isin(["Critical", "Major"])].rule_id.tolist()
    row_ok = ~matrix[blocking].any(axis=1)
    score = row_ok.groupby(batch).mean() * 100

    dims = {}
    for d, ids in rules.groupby("dimension").rule_id:
        dims[f"{d.lower()}_pct"] = (~matrix[list(ids)].any(axis=1)).groupby(batch).mean() * 100

    sc = pd.DataFrame({"quality_score_pct": score, **dims}).round(3)
    sc["rows_checked"] = batch.value_counts().sort_index()
    sc["rows_with_any_defect"] = matrix.any(axis=1).groupby(batch).sum()
    rr = rule_results.groupby("batch_id")
    sc["rules_failed"] = rr.apply(lambda g: (g.status == "FAIL").sum(), include_groups=False)
    sc["critical_rules_failed"] = rr.apply(lambda g: ((g.status == "FAIL") & (g.severity == "Critical")).sum(),
                                           include_groups=False)
    sc["major_rules_failed"] = rr.apply(lambda g: ((g.status == "FAIL") & (g.severity == "Major")).sum(),
                                        include_groups=False)
    so = cfg["signoff"]
    sc["signoff"] = np.where(
        (sc.critical_rules_failed <= so["max_critical_rule_failures"]) & (sc.quality_score_pct >= so["min_quality_score"]),
        "APPROVED", "REJECTED")
    sc.insert(0, "run_id", run_id)
    sc.index.name = "batch_id"
    return rule_results, sc.reset_index()


def validate(input_path: Path, rules_path: Path, out_dir: Path) -> dict:
    cfg = json.loads(Path(rules_path).read_text())
    # read everything as text: type problems are something to find, not to crash on
    df = pd.read_csv(input_path, dtype=str, keep_default_na=False, na_values=[""])
    df[cfg["batch_column"]] = df[cfg["batch_column"]].astype(int)

    run_id = datetime.now().strftime("%Y%m%d%H%M%S")
    matrix, log = run_rules(df, cfg)
    rule_results, scorecard = summarize(df, matrix, cfg, run_id)

    out_dir.mkdir(parents=True, exist_ok=True)
    rule_results.to_csv(out_dir / "rule_results.csv", index=False)
    scorecard.to_csv(out_dir / "batch_scorecard.csv", index=False)
    log.insert(0, "defect_id", np.arange(1, len(log) + 1))
    log.to_csv(out_dir / "defect_log.csv", index=False)
    return {"rows": len(df), "rules": len(cfg["rules"]), "defects": len(log),
            "rule_results": rule_results, "scorecard": scorecard}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default=ROOT / "data" / "raw" / "source_orders.csv", type=Path)
    ap.add_argument("--rules", default=ROOT / "config" / "validation_rules.json", type=Path)
    ap.add_argument("--out", default=ROOT / "data" / "processed", type=Path)
    a = ap.parse_args()

    res = validate(a.input, a.rules, a.out)
    print(f"Rows validated: {res['rows']:,}   Rules: {res['rules']}   Row-level defects logged: {res['defects']:,}\n")
    totals = (res["rule_results"].groupby(["rule_id", "severity", "description"])
              .rows_failed.sum().reset_index())
    print(totals.to_string(index=False))
    print()
    cols = ["batch_id", "rows_checked", "quality_score_pct", "rules_failed", "critical_rules_failed", "signoff"]
    print(res["scorecard"][cols].to_string(index=False))


if __name__ == "__main__":
    main()

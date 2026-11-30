"""
One test per check type. Test IDs (TC-xx) match the Test Cases sheet in the
Excel QA register, so every rule has a traceable test.   Run: pytest -q
"""

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from validator import CHECKS, run_rules, summarize  # noqa: E402

CFG = json.loads((ROOT / "config" / "validation_rules.json").read_text())


def fails(check, values, params=None, df=None):
    s = pd.Series(values, dtype=object)
    return list(CHECKS[check](s, params or {}, df, CFG))


def test_tc01_not_null_flags_missing_and_blank():
    assert fails("not_null", ["a", None, "  ", "b"]) == [False, True, True, False]


def test_tc02_unique_flags_repeats_not_first():
    assert fails("unique", ["1", "2", "1", "1"]) == [False, False, True, True]


def test_tc03_numeric_flags_text():
    assert fails("numeric", ["3", "N/A", "2.5", None]) == [False, True, False, False]


def test_tc04_range_bounds_inclusive_and_ignores_text():
    assert fails("range", ["1", "100", "0", "101", "N/A"], {"min": 1, "max": 100}) == \
        [False, False, True, True, False]


def test_tc05_date_format_rejects_impossible_date():
    assert fails("date_format", ["2026-08-03", "2026-13-45", "03/08/2026"], {"format": "%Y-%m-%d"}) == \
        [False, True, True]


def test_tc06_not_future_uses_reference_date():
    assert fails("not_future", ["2026-09-30", CFG["reference_date"], "2027-06-01"]) == [False, False, True]


def test_tc07_allowed_values():
    assert fails("allowed_values", ["CA", "US", "XX"], {"values": ["CA", "US"]}) == [False, False, True]


def test_tc08_regex_email():
    pattern = next(r for r in CFG["rules"] if r["check"] == "regex")["params"]["pattern"]
    assert fails("regex", ["a@b.com", "not-an-email", "a@b"], {"pattern": pattern}) == [False, True, True]


def test_tc09_line_total_consistency_with_tolerance():
    df = pd.DataFrame({"quantity": ["2", "2", "2"], "unit_price": ["10.00", "10.00", "10.00"],
                       "discount_pct": ["0.1", "0.1", "0.1"]})
    assert fails("line_total", ["18.00", "18.01", "19.80"], {"tolerance": 0.011}, df) == [False, False, True]


def test_tc10_scorecard_and_signoff():
    df = pd.DataFrame({
        "order_line_id": [str(i) for i in range(1, 11)], "order_id": [str(i) for i in range(1, 11)],
        "sku": ["SKU-TOY-00001"] * 10, "batch_id": [1] * 10,
        "customer_id": ["5"] * 10, "store_id": ["ST001"] * 10, "quantity": ["1"] * 10,
        "unit_price": ["10"] * 10, "discount_pct": ["0"] * 10, "order_date": ["2026-08-03"] * 10,
        "country": ["CA"] * 10, "email": ["a@b.com"] * 10, "line_total": ["10"] * 10,
        "category": ["Toys"] * 10, "order_status": ["COMPLETED"] * 10,
    })
    df.loc[0, "quantity"] = "N/A"          # one Critical defect in 10 rows -> 90% score
    df["batch_id"] = df.batch_id.astype(int)
    matrix, log = run_rules(df, CFG)
    _, sc = summarize(df, matrix, CFG, "test")
    assert len(log) == 1 and log.iloc[0].rule_id == "R005"
    assert sc.loc[0, "quality_score_pct"] == 90.0
    assert sc.loc[0, "signoff"] == "REJECTED"


def test_tc11_integer_flags_fractional_quantity():
    assert fails("integer", ["2", "2.0", "24.37", "N/A"]) == [False, False, True, False]


def test_tc12_referential_store_must_exist():
    p = next(r for r in CFG["rules"] if r["check"] == "referential")["params"]
    assert fails("referential", ["ST001", "ST060", "ST061", None], p) == [False, False, True, False]


def test_tc13_group_outlier_flags_extra_zero_within_its_category():
    prices = [str(10 + i % 7) for i in range(60)] + ["120.0"]          # 12.00 keyed as 120.00
    df = pd.DataFrame({"category": ["Grocery"] * 61})
    out = fails("group_outlier", prices, {"group": "category", "threshold": 3.5}, df)
    assert out[-1] and not any(out[:-1])
    # the same $120 is normal in a category where prices run in the hundreds
    df2 = pd.DataFrame({"category": ["Electronics"] * 61})
    assert not fails("group_outlier", [str(100 + i) for i in range(60)] + ["120.0"],
                     {"group": "category", "threshold": 3.5}, df2)[-1]


def test_tc14_date_must_fall_in_batch_week():
    df = pd.DataFrame({"batch_id": [2, 2, 2, 2]})
    p = {"first_batch_start": "2026-08-03", "days_per_batch": 7}       # batch 2 = Aug 10-16
    assert fails("date_in_batch_window", ["2026-08-10", "2026-08-16", "2026-08-17", "2026-08-09"], p, df) == \
        [False, False, True, True]


def test_tc15_domain_typo_but_not_unknown_domain():
    p = {"known_domains": ["gmail.com", "outlook.com"], "max_distance": 2}
    assert fails("domain_typo", ["a@gmail.com", "a@gmial.com", "a@outlok.com", "a@lakeheadu.ca"], p) == \
        [False, True, True, False]


def test_tc16_same_line_under_new_key():
    df = pd.DataFrame({"order_id": ["9", "9", "9", "8"], "sku": ["A", "A", "B", "A"]})
    ids = ["1", "2", "3", "1"]          # id 2 is a re-keyed copy of id 1; the 2nd "1" is R002's job
    p = {"columns": ["order_id", "sku"]}
    assert fails("duplicate_business_key", ids, p, df) == [False, True, False, False]

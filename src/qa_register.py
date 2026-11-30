"""
Build the Excel QA register: qa/QA_Register.xlsx

Sheets
  Overview            what the register is and how to read it
  Validation Rules    every rule from config/validation_rules.json
  Test Cases          one test per check type, status read from pytest's JUnit XML
  Run Results         batch x rule results, FAIL rows highlighted
  Batch Scorecard     quality score per batch; sign-off is an Excel formula that
                      reads the criteria on the Sign-off sheet, so changing a
                      threshold there re-evaluates every batch
  Source-Target Recon discrepancy counts and control totals from SQL
  Sign-off            criteria and reviewer fields

Usage:
    pytest -q --junitxml=qa/test_results.xml   # optional, fills test status
    python src/qa_register.py
"""

import json
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.formatting.rule import CellIsRule, FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
PROC = ROOT / "data" / "processed"
QA = ROOT / "qa"

HEADER_FILL = PatternFill("solid", fgColor="1F3864")
HEADER_FONT = Font(bold=True, color="FFFFFF")
RED = PatternFill("solid", fgColor="F8CBAD")
GREEN = PatternFill("solid", fgColor="C6EFCE")
AMBER = PatternFill("solid", fgColor="FFE699")
THIN = Border(bottom=Side(style="thin", color="D9D9D9"))

TEST_CASES = [
    ("TC-01", "not_null", "R001, R003, R004", "Values: 'a', NULL, '  ', 'b'", "Rows 2 and 3 fail", "test_tc01_not_null_flags_missing_and_blank"),
    ("TC-02", "unique", "R002", "Keys: 1, 2, 1, 1", "First '1' passes, the two repeats fail", "test_tc02_unique_flags_repeats_not_first"),
    ("TC-03", "numeric", "R005", "Values: '3', 'N/A', '2.5', NULL", "Only 'N/A' fails (NULL is a completeness issue)", "test_tc03_numeric_flags_text"),
    ("TC-04", "range", "R006, R007, R008", "1, 100, 0, 101, 'N/A' with min 1, max 100", "0 and 101 fail; bounds inclusive; text ignored", "test_tc04_range_bounds_inclusive_and_ignores_text"),
    ("TC-05", "date_format", "R009", "2026-08-03, 2026-13-45, 03/08/2026", "Impossible date and wrong format fail", "test_tc05_date_format_rejects_impossible_date"),
    ("TC-06", "not_future", "R010", "Dates before, on and after the reference date", "Only the date after the reference date fails", "test_tc06_not_future_uses_reference_date"),
    ("TC-07", "allowed_values", "R011, R014, R015", "CA, US, XX", "XX fails", "test_tc07_allowed_values"),
    ("TC-08", "regex", "R012", "a@b.com, not-an-email, a@b", "Last two fail", "test_tc08_regex_email"),
    ("TC-09", "line_total", "R013", "2 x $10 less 10%: totals 18.00, 18.01, 19.80", "Within 1 cent passes; 19.80 fails", "test_tc09_line_total_consistency_with_tolerance"),
    ("TC-11", "integer", "R016", "2, 2.0, 24.37, N/A", "Only 24.37 fails (quantity/price swapped)", "test_tc11_integer_flags_fractional_quantity"),
    ("TC-12", "referential", "R017", "ST001, ST060, ST061, NULL", "ST061 fails: not in dim_stores.csv", "test_tc12_referential_store_must_exist"),
    ("TC-13", "group_outlier", "R018", "60 grocery prices ~$10-16, one $120", "$120 flagged in Grocery, not in Electronics", "test_tc13_group_outlier_flags_extra_zero_within_its_category"),
    ("TC-14", "date_in_batch_window", "R019", "Batch 2 (Aug 10-16): Aug 10, 16, 17, 9", "Aug 17 and Aug 9 fail; bounds inclusive", "test_tc14_date_must_fall_in_batch_week"),
    ("TC-15", "domain_typo", "R020", "gmail.com, gmial.com, outlok.com, lakeheadu.ca", "Two typos fail; unknown but real domain passes", "test_tc15_domain_typo_but_not_unknown_domain"),
    ("TC-16", "duplicate_business_key", "R021", "Same order+SKU under ids 1 and 2", "Id 2 fails; exact repeat of id 1 left to R002", "test_tc16_same_line_under_new_key"),
    ("TC-10", "end to end", "All", "10 clean rows, 1 with quantity 'N/A'", "1 defect logged, score 90%, batch REJECTED", "test_tc10_scorecard_and_signoff"),
]
TEST_CASES.sort()


def test_status() -> dict:
    xml = QA / "test_results.xml"
    if not xml.exists():
        return {}
    out = {}
    for tc in ET.parse(xml).iter("testcase"):
        failed = tc.find("failure") is not None or tc.find("error") is not None
        out[tc.get("name")] = "FAIL" if failed else "PASS"
    return out


def write_table(ws, df, start_row=1, widths=None):
    for j, col in enumerate(df.columns, 1):
        c = ws.cell(row=start_row, column=j, value=col)
        c.fill, c.font = HEADER_FILL, HEADER_FONT
        c.alignment = Alignment(vertical="center", wrap_text=True)
    for i, row in enumerate(df.itertuples(index=False), start_row + 1):
        for j, v in enumerate(row, 1):
            c = ws.cell(row=i, column=j, value=None if pd.isna(v) else v)
            c.border = THIN
    for j, col in enumerate(df.columns, 1):
        w = (widths or {}).get(col) or min(max(len(str(col)), *(len(str(v)) for v in df[col].head(200))) + 2, 60)
        ws.column_dimensions[get_column_letter(j)].width = w
    ws.freeze_panes = ws.cell(row=start_row + 1, column=1)
    return start_row + len(df)


def status_colors(ws, col_letter, first, last):
    rng = f"{col_letter}{first}:{col_letter}{last}"
    ws.conditional_formatting.add(rng, CellIsRule(operator="equal", formula=['"FAIL"'], fill=RED))
    ws.conditional_formatting.add(rng, CellIsRule(operator="equal", formula=['"REJECTED"'], fill=RED))
    ws.conditional_formatting.add(rng, CellIsRule(operator="equal", formula=['"PASS"'], fill=GREEN))
    ws.conditional_formatting.add(rng, CellIsRule(operator="equal", formula=['"APPROVED"'], fill=GREEN))


def main():
    cfg = json.loads((ROOT / "config" / "validation_rules.json").read_text())
    rules = pd.DataFrame(cfg["rules"])
    results = pd.read_csv(PROC / "rule_results.csv")
    score = pd.read_csv(PROC / "batch_scorecard.csv")
    recon = pd.read_csv(PROC / "recon_by_batch.csv") if (PROC / "recon_by_batch.csv").exists() else None
    ctrl = pd.read_csv(PROC / "control_totals.csv") if (PROC / "control_totals.csv").exists() else None
    tstat = test_status()
    run_id = str(results.run_id.iloc[0])

    wb = Workbook()

    # ---------------------------------------------------------------- Overview
    ws = wb.active
    ws.title = "Overview"
    lines = [
        ("Data Quality QA Register", True),
        ("", False),
        (f"Dataset: {cfg['dataset']}    Run ID: {run_id}    Generated: {date.today().isoformat()}", False),
        (f"Rows validated: {int(score.rows_checked.sum()):,}    Batches: {len(score)}    Rules: {len(rules)}", False),
        ("", False),
        ("Sheets", True),
        ("Validation Rules: every rule, its severity, dimension and pass threshold", False),
        ("Test Cases: the unit test that proves each check type works, with its latest result", False),
        ("Run Results: pass rate for every rule in every batch (FAIL highlighted)", False),
        ("Batch Scorecard: quality score per batch; sign-off is calculated from the Sign-off sheet", False),
        ("Source-Target Recon: discrepancies between source and warehouse, by severity", False),
        ("Sign-off: criteria a batch must meet, and reviewer fields", False),
        ("", False),
        ("Definitions", True),
        ("Quality score = % of rows that pass every Critical and Major rule. Minor rules are reported only.", False),
        ("A rule FAILS for a batch when its pass rate is below the threshold for its severity.", False),
    ]
    for i, (text, bold) in enumerate(lines, 1):
        c = ws.cell(row=i, column=1, value=text)
        c.font = Font(bold=bold, size=14 if i == 1 else 11)
    ws.column_dimensions["A"].width = 110

    # ---------------------------------------------------------------- Rules
    ws = wb.create_sheet("Validation Rules")
    r = rules.copy()
    r["params"] = r.get("params", pd.Series([None] * len(r))).apply(lambda p: json.dumps(p) if isinstance(p, dict) else "")
    r["threshold_pct"] = r.severity.map(cfg["severity_thresholds"])
    r["owner"] = "Data QA"
    r["active"] = "Yes"
    r = r[["rule_id", "column", "check", "params", "severity", "dimension", "threshold_pct", "description", "owner", "active"]]
    last = write_table(ws, r, widths={"params": 45, "description": 55})
    ws.conditional_formatting.add(f"E2:E{last}", CellIsRule(operator="equal", formula=['"Critical"'], fill=RED))
    ws.conditional_formatting.add(f"E2:E{last}", CellIsRule(operator="equal", formula=['"Major"'], fill=AMBER))

    # ---------------------------------------------------------------- Tests
    ws = wb.create_sheet("Test Cases")
    tc = pd.DataFrame(TEST_CASES, columns=["test_id", "check_type", "covers_rules", "test_input",
                                           "expected_result", "pytest_function"])
    tc["latest_result"] = tc.pytest_function.map(tstat).fillna("NOT RUN")
    last = write_table(ws, tc, widths={"test_input": 45, "expected_result": 45, "pytest_function": 48})
    status_colors(ws, "G", 2, last)

    # ---------------------------------------------------------------- Results
    ws = wb.create_sheet("Run Results")
    res = results[["batch_id", "rule_id", "severity", "dimension", "description", "rows_checked",
                   "rows_failed", "pass_rate_pct", "threshold_pct", "status"]]
    last = write_table(ws, res, widths={"description": 50})
    status_colors(ws, "J", 2, last)
    ws.auto_filter.ref = f"A1:J{last}"

    # ---------------------------------------------------------------- Sign-off (criteria first; scorecard refers to it)
    so = wb.create_sheet("Sign-off")
    so["A1"] = "Batch sign-off criteria"
    so["A1"].font = Font(bold=True, size=13)
    so["A3"], so["B3"] = "Max Critical rules failed", cfg["signoff"]["max_critical_rule_failures"]
    so["A4"], so["B4"] = "Min quality score (%)", cfg["signoff"]["min_quality_score"]
    so["A5"], so["B5"] = "Max Critical source-target discrepancies", cfg["signoff"]["max_recon_critical"]
    for cell in ("B3", "B4", "B5"):
        so[cell].fill = AMBER
    so["A7"] = "Change the yellow cells and every batch on the Batch Scorecard re-evaluates."
    so["A9"], so["A10"], so["A11"], so["A12"] = "Reviewed by:", "Date:", "Decision:", "Notes:"
    so.column_dimensions["A"].width = 45
    so.column_dimensions["B"].width = 30

    # ---------------------------------------------------------------- Scorecard
    ws = wb.create_sheet("Batch Scorecard", index=4)
    sc = score.copy()
    if recon is not None:
        sc = sc.merge(recon[["batch_id", "critical"]].rename(columns={"critical": "recon_critical"}),
                      on="batch_id", how="left")
    else:
        sc["recon_critical"] = 0
    cols = ["batch_id", "rows_checked", "rows_with_any_defect", "quality_score_pct", "completeness_pct",
            "validity_pct", "uniqueness_pct", "consistency_pct", "timeliness_pct", "rules_failed",
            "critical_rules_failed", "major_rules_failed", "recon_critical"]
    sc = sc[cols]
    sc["signoff"] = ""
    last = write_table(ws, sc)
    L = {c: get_column_letter(i) for i, c in enumerate(sc.columns, 1)}
    for i in range(2, last + 1):
        ws[f"{L['signoff']}{i}"] = (
            f"=IF(AND({L['critical_rules_failed']}{i}<='Sign-off'!$B$3,"
            f"{L['quality_score_pct']}{i}>='Sign-off'!$B$4,"
            f"{L['recon_critical']}{i}<='Sign-off'!$B$5),\"APPROVED\",\"REJECTED\")")
    status_colors(ws, L["signoff"], 2, last)
    q = L["quality_score_pct"]
    ws.conditional_formatting.add(f"{q}2:{q}{last}",
                                  FormulaRule(formula=[f"{q}2<'Sign-off'!$B$4"], fill=RED))
    tot = last + 2
    ws[f"A{tot}"] = "Total / overall"
    ws[f"A{tot}"].font = Font(bold=True)
    ws[f"B{tot}"] = f"=SUM(B2:B{last})"
    ws[f"C{tot}"] = f"=SUM(C2:C{last})"
    ws[f"{q}{tot}"] = f"=SUMPRODUCT(B2:B{last},{q}2:{q}{last})/B{tot}"
    ws[f"{q}{tot}"].number_format = "0.00"
    ws[f"{L['signoff']}{tot}"] = f'=COUNTIF({L["signoff"]}2:{L["signoff"]}{last},"APPROVED")&" of {len(sc)} approved"'

    # ---------------------------------------------------------------- Recon
    if recon is not None:
        ws = wb.create_sheet("Source-Target Recon", index=5)
        ws["A1"] = "Discrepancies by batch and severity (sql/02_source_target_reconciliation.sql)"
        ws["A1"].font = Font(bold=True)
        last = write_table(ws, recon, start_row=2)
        if ctrl is not None:
            ws.cell(row=last + 2, column=1, value="Control totals: source vs target").font = Font(bold=True)
            write_table(ws, ctrl, start_row=last + 3)
        ws.freeze_panes = None

    QA.mkdir(exist_ok=True)
    out = QA / "QA_Register.xlsx"
    wb.save(out)
    print(f"Wrote {out.relative_to(ROOT)}  ({len(rules)} rules, {len(tc)} test cases, {len(results)} result rows)")


if __name__ == "__main__":
    main()

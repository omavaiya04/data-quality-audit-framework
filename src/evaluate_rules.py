"""
Score the validation rules against the answer key that generate_data.py writes
to data/truth/source_defects.csv (the validator itself never reads it).

Runs the same engine twice on the same data:
  v1 = the original 15 rules (R001-R015)
  v2 = all rules, including the 6 added for defects that look valid (R016-R021)

Reports, per planted defect type, how many rows each rule set caught (recall),
and per rule, how many of its flags were real planted defects (precision).

Usage:
    python src/evaluate_rules.py        (after generate_data.py)
"""

import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from validator import run_rules  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "reports" / "rule_evaluation.md"
V1_RULES = {f"R{i:03d}" for i in range(1, 16)}

# defects whose values look valid on their own
REALISTIC = ["price_x10", "qty_price_swapped", "date_shifted", "email_domain_typo",
             "unknown_store", "rekeyed_duplicate"]


def main():
    cfg = json.loads((ROOT / "config" / "validation_rules.json").read_text())
    df = pd.read_csv(ROOT / "data" / "raw" / "source_orders.csv", dtype=str, keep_default_na=False, na_values=[""])
    df[cfg["batch_column"]] = df[cfg["batch_column"]].astype(int)
    truth = pd.read_csv(ROOT / "data" / "truth" / "source_defects.csv", dtype={"order_line_id": str})

    matrix, _ = run_rules(df, cfg)
    ids = df[cfg["key_column"]]
    v1_cols = [c for c in matrix.columns if c in V1_RULES]
    caught = {
        "v1": set(ids[matrix[v1_cols].any(axis=1)]),
        "v2": set(ids[matrix.any(axis=1)]),
    }

    rows = []
    for defect, g in truth.groupby("defect", sort=False):
        planted = set(g.order_line_id)
        rows.append({"defect": defect, "kind": "looks valid" if defect in REALISTIC else "obvious",
                     "planted": len(planted),
                     "v1_caught": len(planted & caught["v1"]), "v2_caught": len(planted & caught["v2"])})
    res = pd.DataFrame(rows)
    res["v1_recall"] = res.v1_caught / res.planted
    res["v2_recall"] = res.v2_caught / res.planted

    all_planted = set(truth.order_line_id)
    prec = []
    for r in cfg["rules"]:
        flagged = set(ids[matrix[r["rule_id"]]])
        if flagged:
            hit = len(flagged & all_planted)
            prec.append({"rule_id": r["rule_id"], "severity": r["severity"], "description": r["description"],
                         "flagged": len(flagged), "planted": hit, "precision": hit / len(flagged)})
    prec = pd.DataFrame(prec)

    def totals(kind):
        part = res[res.kind == kind]
        n = part.planted.sum()
        return n, part.v1_caught.sum(), part.v2_caught.sum()

    L = ["# Rule evaluation (seed 7)", "",
         "Scored against the answer key in `data/truth/`. Same data for both rule sets.", "",
         "## Detection by defect type", "",
         "| Defect | Kind | Planted | v1 caught (15 rules) | v2 caught (21 rules) |", "|---|---|---|---|---|"]
    for _, r in res.sort_values(["kind", "defect"]).iterrows():
        L.append(f"| {r.defect} | {r.kind} | {r.planted:,} | {r.v1_caught:,} ({r.v1_recall:.1%}) | "
                 f"{r.v2_caught:,} ({r.v2_recall:.1%}) |")
    L += ["", "| Totals | Planted | v1 caught | v2 caught |", "|---|---|---|---|"]
    for kind in ["obvious", "looks valid"]:
        n, a, b = totals(kind)
        L.append(f"| {kind} defects | {n:,} | {a:,} ({a / n:.1%}) | {b:,} ({b / n:.1%}) |")
    L += ["", "## Precision by rule", "",
          "Share of each rule's flags that are planted defects. Below 100% means false alarms on clean rows.", "",
          "| Rule | Severity | Description | Flagged | Planted | Precision |", "|---|---|---|---|---|---|"]
    for _, r in prec.iterrows():
        L.append(f"| {r.rule_id} | {r.severity} | {r.description} | {r.flagged:,} | {r.planted:,} | {r.precision:.1%} |")

    text = "\n".join(L) + "\n"
    REPORT.parent.mkdir(exist_ok=True)
    REPORT.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()

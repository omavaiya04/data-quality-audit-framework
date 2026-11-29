"""
Build Power BI model files in powerbi/ and a quality-trend chart in reports/.

  batch_scorecard.csv   one row per batch, rule-based score + SQL recon counts + final sign-off
  rule_results.csv      batch x rule pass rates
  defect_log.csv        row-level defects from the Python validator
  discrepancy_log.csv   source-target discrepancies from SQL, with fix priority
  control_totals.csv    row counts and amounts per batch, source vs target
  dim_rules.csv         rule dimension table

Usage:
    python src/export_powerbi.py
"""

import json
import shutil
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PROC = ROOT / "data" / "processed"
PBI = ROOT / "powerbi"
REPORTS = ROOT / "reports"


def main():
    PBI.mkdir(exist_ok=True)
    REPORTS.mkdir(exist_ok=True)
    cfg = json.loads((ROOT / "config" / "validation_rules.json").read_text())

    sc = pd.read_csv(PROC / "batch_scorecard.csv")
    recon = pd.read_csv(PROC / "recon_by_batch.csv")
    sc = sc.merge(recon.add_prefix("recon_").rename(columns={"recon_batch_id": "batch_id"}), on="batch_id", how="left")
    # final sign-off uses the same three criteria as the Excel register
    sc["final_signoff"] = np.where(
        (sc.critical_rules_failed <= cfg["signoff"]["max_critical_rule_failures"])
        & (sc.quality_score_pct >= cfg["signoff"]["min_quality_score"])
        & (sc.recon_critical <= cfg["signoff"]["max_recon_critical"]),
        "APPROVED", "REJECTED")
    start = pd.Timestamp("2026-08-03")
    sc["week_start"] = (start + pd.to_timedelta((sc.batch_id - 1) * 7, unit="D")).dt.date
    sc.to_csv(PBI / "batch_scorecard.csv", index=False)

    for f in ["rule_results.csv", "defect_log.csv", "discrepancy_log.csv", "control_totals.csv"]:
        shutil.copy(PROC / f, PBI / f)
    rules = pd.DataFrame(cfg["rules"]).drop(columns=["params"], errors="ignore")
    rules["threshold_pct"] = rules.severity.map(cfg["severity_thresholds"])
    rules.to_csv(PBI / "dim_rules.csv", index=False)

    # chart
    fig, ax = plt.subplots(figsize=(9, 4.2))
    colors = ["#2E7D32" if s == "APPROVED" else "#C62828" for s in sc.final_signoff]
    ax.bar(sc.batch_id, sc.quality_score_pct, color=colors)
    ax.axhline(cfg["signoff"]["min_quality_score"], ls="--", color="#555", lw=1,
               label=f"Sign-off threshold ({cfg['signoff']['min_quality_score']:.0f}%)")
    ax.legend(loc="upper left", frameon=False, fontsize=9)
    ax.text(6, sc.loc[sc.batch_id == 6, "quality_score_pct"].iloc[0] - 0.5, "failed\nSQL recon", ha="center",
            va="top", fontsize=8, color="white")
    for b, s, r in zip(sc.batch_id, sc.quality_score_pct, sc.final_signoff):
        ax.text(b, s + 0.08, f"{s:.2f}%", ha="center", fontsize=9)
    ax.set_ylim(92, 101)
    ax.set_xlim(0.4, 8.6)
    ax.set_xticks(sc.batch_id)
    ax.set_xlabel("Weekly batch")
    ax.set_ylabel("Quality score (%)")
    ax.set_title("Row-level quality score by batch (green = approved, red = rejected)")
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(REPORTS / "quality_score_by_batch.png", dpi=120)
    plt.close(fig)

    for f in sorted(PBI.glob("*.csv")):
        print(f"{f.name:<22} {sum(1 for _ in open(f)) - 1:>8,} rows")
    print(sc[["batch_id", "quality_score_pct", "critical_rules_failed", "recon_critical", "final_signoff"]].to_string(index=False))


if __name__ == "__main__":
    main()

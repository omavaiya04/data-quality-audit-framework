"""
Generate synthetic order-line data for the validation framework.

  data/raw/source_orders.csv   what the order system exported (8 weekly batches)
  data/raw/target_orders.csv   what landed in the warehouse after the ETL load

Defects are injected at known rates so the framework's results can be checked
against what was planted. Batch 5 simulates a bad ETL deployment (defect
rates spike), and batches 6-8 simulate the fix rolling out.

Usage:
    python src/generate_data.py --rows 520000 --seed 7
"""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"

CATEGORIES = {
    "Electronics": (40, 900), "Home & Kitchen": (8, 250), "Grocery": (2, 40),
    "Apparel": (10, 150), "Toys": (5, 120), "Health & Beauty": (4, 80), "Sports": (10, 400),
}
STORES = [f"ST{n:03d}" for n in range(1, 61)]
COUNTRIES = ["CA"] * 8 + ["US"] * 2
PAYMENT = ["CREDIT", "DEBIT", "GIFT_CARD", "CASH"]
STATUS = ["COMPLETED", "RETURNED", "CANCELLED"]
STATUS_TARGET = {"COMPLETED": "Completed", "RETURNED": "Returned", "CANCELLED": "Cancelled"}

# per-batch defect multiplier: batch 5 = bad deployment, 6-8 = fix rolling out
BATCH_MULT = {1: 1.0, 2: 1.1, 3: 0.9, 4: 1.0, 5: 4.0, 6: 1.6, 7: 0.6, 8: 0.4}


def clean_orders(n, rng):
    # two lines per order; batch and date are decided per order so lines agree
    order_idx = np.arange(n) // 2
    n_orders = order_idx[-1] + 1
    batch = np.sort(rng.integers(1, 9, n_orders))[order_idx]
    day = rng.integers(0, 7, n_orders)[order_idx]
    start = pd.Timestamp("2026-08-03")
    order_date = start + pd.to_timedelta((batch - 1) * 7 + day, unit="D")
    cat = rng.choice(list(CATEGORIES), n, p=[0.12, 0.16, 0.28, 0.16, 0.08, 0.12, 0.08])
    lo = np.array([CATEGORIES[c][0] for c in cat])
    hi = np.array([CATEGORIES[c][1] for c in cat])
    price = np.round(lo + (hi - lo) * rng.beta(1.5, 4, n), 2)
    qty = rng.choice([1, 1, 1, 2, 2, 3, 4, 6], n)
    cust = rng.integers(10_000, 90_000, n_orders)[order_idx]
    disc = np.where(rng.random(n) < 0.25, rng.choice([0.05, 0.10, 0.15, 0.20, 0.30], n), 0.0)
    df = pd.DataFrame({
        "order_line_id": np.arange(1_000_001, 1_000_001 + n),
        "order_id": order_idx + 500_001,
        "batch_id": batch,
        "order_date": order_date.strftime("%Y-%m-%d"),
        "customer_id": cust,
        "store_id": rng.choice(STORES, n_orders)[order_idx],
        "country": rng.choice(COUNTRIES, n_orders)[order_idx],
        "category": cat,
        "sku": [f"SKU-{c[:3].upper()}-{s:05d}" for c, s in zip(cat, rng.integers(0, 99_999, n))],
        "quantity": qty,
        "unit_price": price,
        "discount_pct": disc,
        "payment_method": rng.choice(PAYMENT, n_orders, p=[0.55, 0.30, 0.05, 0.10])[order_idx],
        "order_status": rng.choice(STATUS, n, p=[0.92, 0.05, 0.03]),
        "email": [f"cust{c}@example.com" for c in cust],
    })
    df["line_total"] = np.round(df.quantity * df.unit_price * (1 - df.discount_pct), 2)
    return df


def inject(df, rng, rate, fn):
    """Apply fn to a random subset whose size depends on each row's batch multiplier."""
    p = rate * df.batch_id.map(BATCH_MULT).to_numpy()
    mask = rng.random(len(df)) < p
    fn(df, mask)
    return int(mask.sum())


def make_source(df, rng):
    df = df.astype({"quantity": object, "unit_price": object, "order_date": object, "email": object})
    planted = {}
    df["customer_id"] = df.customer_id.astype("Int64")
    planted["null_customer_id"] = inject(df, rng, 0.004, lambda d, m: d.loc.__setitem__((m, "customer_id"), pd.NA))
    planted["null_store_id"] = inject(df, rng, 0.002, lambda d, m: d.loc.__setitem__((m, "store_id"), None))
    planted["bad_qty_type"] = inject(df, rng, 0.0015, lambda d, m: d.loc.__setitem__((m, "quantity"), "N/A"))
    planted["negative_qty"] = inject(df, rng, 0.001, lambda d, m: d.loc.__setitem__((m, "quantity"), -1))
    planted["zero_price"] = inject(df, rng, 0.001, lambda d, m: d.loc.__setitem__((m, "unit_price"), 0.0))
    planted["bad_discount"] = inject(df, rng, 0.0008, lambda d, m: d.loc.__setitem__((m, "discount_pct"), 1.5))
    planted["bad_date"] = inject(df, rng, 0.0008, lambda d, m: d.loc.__setitem__((m, "order_date"), "2026-13-45"))
    planted["future_date"] = inject(df, rng, 0.0005, lambda d, m: d.loc.__setitem__((m, "order_date"), "2027-06-01"))
    planted["bad_country"] = inject(df, rng, 0.0007, lambda d, m: d.loc.__setitem__((m, "country"), "XX"))
    planted["bad_email"] = inject(df, rng, 0.002, lambda d, m: d.loc.__setitem__((m, "email"), "not-an-email"))

    def wrong_total(d, m):
        d.loc[m, "line_total"] = (d.loc[m, "line_total"] * 1.1).round(2)
    planted["line_total_mismatch"] = inject(df, rng, 0.0015, wrong_total)

    # exact duplicate rows (export retried after a timeout)
    dup_mask = rng.random(len(df)) < 0.002 * df.batch_id.map(BATCH_MULT).to_numpy()
    planted["duplicate_rows"] = int(dup_mask.sum())
    df = pd.concat([df, df[dup_mask]]).sort_values(["batch_id", "order_line_id"]).reset_index(drop=True)
    return df, planted


def make_target(src, rng):
    """The warehouse copy: one row per order_line_id, with load defects."""
    t = src.drop_duplicates("order_line_id").copy()
    mult = t.batch_id.map(BATCH_MULT).to_numpy()
    planted = {}

    dropped = rng.random(len(t)) < 0.0015 * mult        # rows lost in load
    planted["missing_in_target"] = int(dropped.sum())
    t = t[~dropped]
    mult = t.batch_id.map(BATCH_MULT).to_numpy()

    t["order_status"] = t.order_status.map(STATUS_TARGET)  # warehouse uses title case
    r = rng.random(len(t))
    m = r < 0.001 * mult                                   # status mapped wrong
    t.loc[m, "order_status"] = "Completed"
    planted["status_mismatch_attempted"] = int(m.sum())

    m = (r >= 0.001 * mult) & (r < 0.002 * mult)           # amount drift (currency conversion bug)
    t.loc[m, "line_total"] = (pd.to_numeric(t.loc[m, "line_total"]) * 1.0135).round(2)
    planted["amount_mismatch"] = int(m.sum())

    m = (r >= 0.002 * mult) & (r < 0.006 * mult)           # float truncation, off by one cent
    t.loc[m, "line_total"] = (pd.to_numeric(t.loc[m, "line_total"]) - 0.01).round(2)
    planted["rounding_diff"] = int(m.sum())

    m = (r >= 0.006 * mult) & (r < 0.008 * mult)           # sku truncated to 10 chars
    t.loc[m, "sku"] = t.loc[m, "sku"].str[:10]
    planted["sku_truncated"] = int(m.sum())

    # rows in target that never existed in source (test data left behind)
    k = 120
    extra = t.sample(k, random_state=int(rng.integers(1e9))).copy()
    extra["order_line_id"] = np.arange(9_000_001, 9_000_001 + k)
    planted["unexpected_in_target"] = k
    t = pd.concat([t, extra], ignore_index=True)
    t = t.rename(columns={"line_total": "net_amount"})
    return t, planted


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=520_000)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    rng = np.random.default_rng(args.seed)
    RAW.mkdir(parents=True, exist_ok=True)

    clean = clean_orders(args.rows, rng)
    src, p_src = make_source(clean, rng)
    tgt, p_tgt = make_target(src, rng)
    src.to_csv(RAW / "source_orders.csv", index=False)
    tgt.to_csv(RAW / "target_orders.csv", index=False)

    planted = pd.DataFrame(
        [("source", k, v) for k, v in p_src.items()] + [("target", k, v) for k, v in p_tgt.items()],
        columns=["dataset", "defect", "rows_planted"])
    planted.to_csv(RAW / "planted_defects.csv", index=False)

    print(f"Source rows: {len(src):,}   Target rows: {len(tgt):,}")
    print(planted.to_string(index=False))


if __name__ == "__main__":
    main()

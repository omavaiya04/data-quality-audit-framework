"""
Generate synthetic order-line data for the validation framework.

  data/raw/source_orders.csv   what the order system exported (8 weekly batches)
  data/raw/target_orders.csv   what landed in the warehouse after the ETL load
  data/truth/source_defects.csv  answer key: every planted source defect, by row
                                 (used only by evaluate_rules.py)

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
TRUTH = ROOT / "data" / "truth"

CATEGORIES = {
    "Electronics": (40, 900), "Home & Kitchen": (8, 250), "Grocery": (2, 40),
    "Apparel": (10, 150), "Toys": (5, 120), "Health & Beauty": (4, 80), "Sports": (10, 400),
}
STORES = [f"ST{n:03d}" for n in range(1, 61)]
COUNTRIES = ["CA"] * 8 + ["US"] * 2
PAYMENT = ["CREDIT", "DEBIT", "GIFT_CARD", "CASH"]
STATUS = ["COMPLETED", "RETURNED", "CANCELLED"]
EMAIL_DOMAINS = ["gmail.com", "outlook.com", "yahoo.ca", "hotmail.com", "icloud.com"]
# realistic domain typos that a regex happily accepts
DOMAIN_TYPOS = {"gmail.com": ["gmial.com", "gmail.co", "gmal.com"], "outlook.com": ["outlok.com", "outlook.co"],
                "yahoo.ca": ["yahooo.ca", "yaho.ca"], "hotmail.com": ["hotmial.com", "hotmail.co"],
                "icloud.com": ["iclod.com", "icloud.co"]}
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
    # genuine premium items (a $2,500 TV, a $180 olive oil): real prices far
    # above the usual range, so a statistical price check will flag some clean rows
    premium = rng.random(n) < 0.003
    price[premium] = np.round(price[premium] * rng.uniform(3, 8, premium.sum()), 2)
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
        "email": [f"cust{c}@{d}" for c, d in zip(cust, rng.choice(EMAIL_DOMAINS, n_orders)[order_idx])],
    })
    df["line_total"] = np.round(df.quantity * df.unit_price * (1 - df.discount_pct), 2)
    return df


TRUTH_ROWS = []   # (order_line_id, defect) for every planted source defect


def inject(df, rng, rate, fn, name=None, only=None):
    """Apply fn to a random subset whose size depends on each row's batch multiplier.
    only: optional boolean mask of rows allowed to receive this defect."""
    p = rate * df.batch_id.map(BATCH_MULT).to_numpy()
    mask = rng.random(len(df)) < p
    if only is not None:
        mask &= only
    fn(df, mask)
    if name:
        TRUTH_ROWS.extend((i, name) for i in df.loc[mask, "order_line_id"])
    return int(mask.sum())


def make_source(df, rng):
    df = df.astype({"quantity": object, "unit_price": object, "order_date": object, "email": object})
    planted = {}
    df["customer_id"] = df.customer_id.astype("Int64")
    planted["null_customer_id"] = inject(df, rng, 0.004, lambda d, m: d.loc.__setitem__((m, "customer_id"), pd.NA), "null_customer_id")
    planted["null_store_id"] = inject(df, rng, 0.002, lambda d, m: d.loc.__setitem__((m, "store_id"), None), "null_store_id")
    planted["bad_qty_type"] = inject(df, rng, 0.0015, lambda d, m: d.loc.__setitem__((m, "quantity"), "N/A"), "bad_qty_type")
    planted["negative_qty"] = inject(df, rng, 0.001, lambda d, m: d.loc.__setitem__((m, "quantity"), -1), "negative_qty")
    planted["zero_price"] = inject(df, rng, 0.001, lambda d, m: d.loc.__setitem__((m, "unit_price"), 0.0), "zero_price")
    planted["bad_discount"] = inject(df, rng, 0.0008, lambda d, m: d.loc.__setitem__((m, "discount_pct"), 1.5), "bad_discount")
    planted["bad_date"] = inject(df, rng, 0.0008, lambda d, m: d.loc.__setitem__((m, "order_date"), "2026-13-45"), "bad_date")
    planted["future_date"] = inject(df, rng, 0.0005, lambda d, m: d.loc.__setitem__((m, "order_date"), "2027-06-01"), "future_date")
    planted["bad_country"] = inject(df, rng, 0.0007, lambda d, m: d.loc.__setitem__((m, "country"), "XX"), "bad_country")
    planted["bad_email"] = inject(df, rng, 0.002, lambda d, m: d.loc.__setitem__((m, "email"), "not-an-email"), "bad_email")

    def wrong_total(d, m):
        d.loc[m, "line_total"] = (d.loc[m, "line_total"] * 1.1).round(2)
    planted["line_total_mismatch"] = inject(df, rng, 0.0015, wrong_total, "line_total_mismatch")

    # ---- realistic defects: every value still looks valid on its own ----
    # only applied to rows with no obvious defect, so each row has one known cause
    planted_ids = {i for i, _ in TRUTH_ROWS}
    clean = ~df.order_line_id.isin(planted_ids).to_numpy()

    def price_x10(d, m):                      # extra zero keyed in; total recalculated, so it is consistent
        d.loc[m, "unit_price"] = (d.loc[m, "unit_price"].astype(float) * 10).round(2)
        d.loc[m, "line_total"] = (d.loc[m, "quantity"].astype(float) * d.loc[m, "unit_price"].astype(float)
                                  * (1 - d.loc[m, "discount_pct"])).round(2)
    planted["price_x10"] = inject(df, rng, 0.0015, price_x10, "price_x10", clean)
    clean &= ~df.order_line_id.isin({i for i, _ in TRUTH_ROWS}).to_numpy()

    def swap_qty_price(d, m):                 # columns swapped in a mapping; product unchanged
        q, p = d.loc[m, "quantity"].copy(), d.loc[m, "unit_price"].copy()
        d.loc[m, "quantity"], d.loc[m, "unit_price"] = p.values, q.astype(float).values
    planted["qty_price_swapped"] = inject(df, rng, 0.0008, swap_qty_price, "qty_price_swapped", clean)
    clean &= ~df.order_line_id.isin({i for i, _ in TRUTH_ROWS}).to_numpy()

    def shift_date(d, m):                     # timezone / late-posting bug: a real date, wrong week
        days = rng.choice([-10, -7, -5, -3, -2, -1, 1, 2, 3, 5, 7, 10], m.sum())
        d.loc[m, "order_date"] = (pd.to_datetime(d.loc[m, "order_date"]) + pd.to_timedelta(days, unit="D")
                                  ).dt.strftime("%Y-%m-%d").values
    planted["date_shifted"] = inject(df, rng, 0.0015, shift_date, "date_shifted", clean)
    clean &= ~df.order_line_id.isin({i for i, _ in TRUTH_ROWS}).to_numpy()

    def domain_typo(d, m):
        def f(e):
            local, dom = e.split("@")
            return f"{local}@{rng.choice(DOMAIN_TYPOS[dom])}"
        d.loc[m, "email"] = [f(e) for e in d.loc[m, "email"]]
    planted["email_domain_typo"] = inject(df, rng, 0.0015, domain_typo, "email_domain_typo", clean)
    clean &= ~df.order_line_id.isin({i for i, _ in TRUTH_ROWS}).to_numpy()

    def unknown_store(d, m):                  # store closed / code never set up in the store table
        d.loc[m, "store_id"] = [f"ST{x:03d}" for x in rng.integers(61, 100, m.sum())]
    planted["unknown_store"] = inject(df, rng, 0.0008, unknown_store, "unknown_store", clean)
    clean &= ~df.order_line_id.isin({i for i, _ in TRUTH_ROWS}).to_numpy()

    # the same line re-exported under a new key (a retry that minted new IDs)
    rk = rng.random(len(df)) < 0.0012 * df.batch_id.map(BATCH_MULT).to_numpy()
    rk &= clean
    rekeyed = df[rk].copy()
    rekeyed["order_line_id"] = np.arange(2_000_001, 2_000_001 + len(rekeyed))
    TRUTH_ROWS.extend((i, "rekeyed_duplicate") for i in rekeyed.order_line_id)
    planted["rekeyed_duplicate"] = len(rekeyed)
    df = pd.concat([df, rekeyed], ignore_index=True)

    # exact duplicate rows (export retried after a timeout)
    dup_mask = rng.random(len(df)) < 0.002 * df.batch_id.map(BATCH_MULT).to_numpy()
    planted["duplicate_rows"] = int(dup_mask.sum())
    TRUTH_ROWS.extend((i, "duplicate_rows") for i in df.loc[dup_mask, "order_line_id"])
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
    # row-level answer key, kept apart from the raw data: the validator never
    # reads it, only src/evaluate_rules.py does, to score the rules
    TRUTH.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(TRUTH_ROWS, columns=["order_line_id", "defect"]).to_csv(TRUTH / "source_defects.csv", index=False)

    print(f"Source rows: {len(src):,}   Target rows: {len(tgt):,}")
    print(planted.to_string(index=False))


if __name__ == "__main__":
    main()

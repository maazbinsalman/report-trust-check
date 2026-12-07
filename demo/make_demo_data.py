"""Create the demo databases for a fictional distributor, Halden Supply.

    source.db        the ERP: orders, order lines, returns, customers, products, cost history
    report.db        the reporting model built from it, with four problems planted on purpose
    new_platform.db  the same reporting model rebuilt on a "new platform", with one difference

The problems are ones I've met in real reporting work, recreated on made-up data:
    1. A join to cost history with no date filter duplicates lines for products whose cost changed.
    2. The report takes the order date from the UTC timestamp, but the business day is US Eastern,
       so late-evening orders land on the next day (and sometimes the next month).
    3. The returns load filters on region code 'W', but West's code is stored as 'W ' (trailing space),
       so West's returns never reach the report.
    4. The refresh ran at 6 pm on the last day, so orders entered after that are missing.
The migrated model fixes nothing above, but counts customers through an inner join to the
customer table, which drops orders from customers created after the customer extract.

Usage: python make_demo_data.py --out demo_data
"""
import argparse
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

SEED = 7
START, END = datetime(2025, 1, 1, 5), datetime(2026, 7, 1, 5)    # 1 Jan 2025 to 30 Jun 2026, Eastern time
REFRESH_CUTOFF_UTC = datetime(2026, 6, 30, 23, 0)                   # 6 pm Eastern on 30 Jun
BUSINESS_TZ_OFFSET = timedelta(hours=-5)                             # US Eastern, kept simple: no DST


def build_source(rng):
    regions = ["N", "S", "E", "W "]                                   # 'W ' has the trailing space
    customers = pd.DataFrame({
        "customer_id": np.arange(1, 1501),
        "customer_name": [f"Customer {i:04d}" for i in range(1, 1501)],
        "region_code": rng.choice(regions, 1500, p=[.3, .25, .25, .2]),
        "created_at": [START + timedelta(days=int(d)) for d in rng.integers(-400, 520, 1500)],
    })
    cats = ["Plumbing", "Electrical", "HVAC", "Tools", "Fasteners", "Safety"]
    products = pd.DataFrame({
        "product_id": np.arange(1, 401),
        "sku": [f"SKU-{i:05d}" for i in range(1, 401)],
        "category": rng.choice(cats, 400),
        "list_price": np.round(rng.lognormal(2.6, 0.6, 400), 2),
    })
    # cost history: every product has one row; 9 products changed cost during the period
    cost = products[["product_id"]].assign(
        unit_cost=np.round(products.list_price * rng.uniform(.62, .8, 400), 2),
        valid_from="2024-01-01", valid_to="9999-12-31")
    changed = rng.choice(products.product_id, 9, replace=False)
    first = cost[cost.product_id.isin(changed)].copy()
    cost.loc[cost.product_id.isin(changed), "valid_from"] = "2025-09-01"
    cost.loc[cost.product_id.isin(changed), "unit_cost"] *= 1.06
    first["valid_to"] = "2025-08-31"
    cost = pd.concat([first, cost]).round({"unit_cost": 2}).reset_index(drop=True)

    # orders: busier on weekdays, a few in the evening; timestamps stored in UTC
    n = 24000
    secs = rng.integers(0, int((END - START).total_seconds()), n)
    ts = pd.to_datetime([START + timedelta(seconds=int(s)) for s in secs])
    ts = ts.sort_values()
    orders = pd.DataFrame({"order_id": np.arange(100001, 100001 + n), "ordered_at_utc": ts,
                           "customer_id": rng.integers(1, 1501, n)})
    # 40 orders from 25 brand-new customers created after the customer extract (used by the migration check)
    new_cust = pd.DataFrame({"customer_id": np.arange(1501, 1526),
                             "customer_name": [f"Customer {i:04d}" for i in range(1501, 1526)],
                             "region_code": rng.choice(regions, 25), "created_at": datetime(2026, 6, 20)})
    customers = pd.concat([customers, new_cust], ignore_index=True)
    late = orders.sample(40, random_state=SEED).index
    orders.loc[late, "customer_id"] = rng.integers(1501, 1526, 40)
    orders.loc[late, "ordered_at_utc"] = [datetime(2026, 6, 22) + timedelta(hours=int(h)) for h in rng.integers(0, 190, 40)]
    orders = orders.sort_values("ordered_at_utc").reset_index(drop=True)

    lines = []
    for oid in orders.order_id:
        k = rng.integers(1, 7)
        pids = rng.choice(products.product_id, k, replace=False)
        qty = rng.integers(1, 25, k)
        price = products.set_index("product_id").loc[pids, "list_price"].to_numpy() * rng.uniform(.9, 1.0, k)
        for p, q, pr in zip(pids, qty, price):
            lines.append((oid, int(p), int(q), round(float(pr), 2)))
    lines = pd.DataFrame(lines, columns=["order_id", "product_id", "qty", "unit_price"])
    lines.insert(0, "line_id", np.arange(1, len(lines) + 1))

    ret = lines.sample(frac=0.035, random_state=SEED)
    returns = pd.DataFrame({"return_id": np.arange(1, len(ret) + 1), "line_id": ret.line_id.values,
                            "qty_returned": np.maximum(1, (ret.qty * rng.uniform(.2, 1, len(ret))).astype(int)).values})
    return customers, products, cost, orders, lines, returns


def write(db, tables):
    db.unlink(missing_ok=True)
    con = sqlite3.connect(db)
    for name, df in tables.items():
        df.to_sql(name, con, index=False)
    con.commit()
    return con


def build_report(src, dst, new_platform=False):
    """The reporting model, built the way the (flawed) pipeline builds it."""
    dst.unlink(missing_ok=True)
    con = sqlite3.connect(dst)
    con.execute(f"ATTACH '{src}' AS erp")
    con.executescript(f"""
    -- problem 2: business date taken from the UTC timestamp
    -- problem 4: refresh cut-off
    CREATE TABLE fact_sales AS
    SELECT o.order_id, l.line_id, o.customer_id, l.product_id,
           date(o.ordered_at_utc) AS order_date,
           l.qty, ROUND(l.qty * l.unit_price, 2) AS gross_sales,
           ROUND(l.qty * c.unit_cost, 2) AS cost
    FROM erp.orders o
    JOIN erp.order_lines l ON l.order_id = o.order_id
    JOIN erp.cost_history c ON c.product_id = l.product_id      -- problem 1: no valid_from/valid_to filter
    WHERE o.ordered_at_utc < '{REFRESH_CUTOFF_UTC:%Y-%m-%d %H:%M:%S}';

    CREATE TABLE fact_returns AS
    SELECT r.return_id, l.line_id, o.order_id, cu.region_code, date(o.ordered_at_utc) AS order_date,
           ROUND(r.qty_returned * l.unit_price, 2) AS returned_sales
    FROM erp.returns r
    JOIN erp.order_lines l ON l.line_id = r.line_id
    JOIN erp.orders o ON o.order_id = l.order_id
    JOIN erp.customers cu ON cu.customer_id = o.customer_id
    WHERE TRIM(cu.region_code) IN ('N','S','E') OR cu.region_code = 'W'; -- problem 3: 'W ' never matches

    CREATE TABLE dim_customer AS
    SELECT customer_id, TRIM(region_code) AS region FROM erp.customers
    WHERE created_at < '2026-06-15';                               -- customer extract taken mid-June
    """)
    if new_platform:
        # migrated model: active customers now counted through an inner join to dim_customer
        con.execute("CREATE VIEW v_active_customers AS SELECT substr(f.order_date,1,7) AS month, "
                    "COUNT(DISTINCT f.customer_id) AS value FROM fact_sales f "
                    "JOIN dim_customer d ON d.customer_id = f.customer_id GROUP BY 1")
    else:
        con.execute("CREATE VIEW v_active_customers AS SELECT substr(order_date,1,7) AS month, "
                    "COUNT(DISTINCT customer_id) AS value FROM fact_sales GROUP BY 1")
    con.execute("DETACH erp")
    con.commit()
    con.close()


def main(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(SEED)
    customers, products, cost, orders, lines, returns = build_source(rng)
    orders["ordered_at_utc"] = orders.ordered_at_utc.dt.strftime("%Y-%m-%d %H:%M:%S")
    customers["created_at"] = pd.to_datetime(customers.created_at).dt.strftime("%Y-%m-%d")
    con = write(out / "source.db", {"customers": customers, "products": products, "cost_history": cost,
                                    "orders": orders, "order_lines": lines, "returns": returns})
    con.close()
    build_report(out / "source.db", out / "report.db")
    build_report(out / "source.db", out / "new_platform.db", new_platform=True)
    print(f"Wrote {len(orders):,} orders, {len(lines):,} lines, {len(returns):,} returns to {out}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", default="demo_data")
    main(p.parse_args().out)

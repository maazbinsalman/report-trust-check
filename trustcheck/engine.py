"""Run paired queries against two databases and explain any difference.

A check is one measure (net sales, units, active customers...) defined twice: once the way the
source system would calculate it, once the way the report does. Both queries return the same
grain columns plus a `value`. Each grain cell passes if the two values agree within tolerance.

When a check fails and has a `detail` section, the engine compares the rows underneath, key by
key, and sorts every difference into a plain cause:
    duplicated in target   the same key appears more than once (usually a join fan-out)
    moved period           same key and value, different period (usually a date or time zone rule)
    missing from target    in the source only
    extra in target        in the target only
    value differs          same key and period, different value
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

import pandas as pd


def connect(spec, base="."):
    """A database entry in the config is either a SQLite path or a table such as
    { type = "powerbi" } for a published Power BI model. For SQL Server or Snowflake,
    swap in any DB-API connection (pyodbc, snowflake-connector) here."""
    from pathlib import Path
    if isinstance(spec, dict) and spec.get("type") == "powerbi":
        from .powerbi import from_config
        return from_config(spec)
    return sqlite3.connect(f"file:{Path(base) / spec}?mode=ro", uri=True)


def fetch(conn, query: str) -> pd.DataFrame:
    """SQL through a DB-API connection, or DAX through a Power BI model."""
    if hasattr(conn, "query"):
        return conn.query(query)
    return pd.read_sql(query, conn)


@dataclass
class Result:
    name: str
    grain: list
    cells: pd.DataFrame                      # grain..., source, target, diff, diff_pct, ok
    causes: pd.DataFrame = field(default_factory=pd.DataFrame)
    examples: pd.DataFrame = field(default_factory=pd.DataFrame)
    hints: list = field(default_factory=list)

    @property
    def ok(self):
        return bool(self.cells.ok.all())

    @property
    def matched(self):
        return int(self.cells.ok.sum()), len(self.cells)


def compare(src: pd.DataFrame, tgt: pd.DataFrame, grain, tol_pct, tol_abs):
    if not grain:
        src, tgt = src.assign(_all="Total"), tgt.assign(_all="Total")
        grain = ["_all"]
    m = src.rename(columns={"value": "source"}).merge(
        tgt.rename(columns={"value": "target"}), on=grain, how="outer")
    m[["source", "target"]] = m[["source", "target"]].fillna(0.0)
    m["diff"] = m.target - m.source
    m["diff_pct"] = (m["diff"] / m.source.where(m.source != 0)) * 100
    limit = (m.source.abs() * tol_pct / 100).clip(lower=tol_abs)
    m["ok"] = m["diff"].abs() <= limit
    return m.sort_values(grain).reset_index(drop=True)


def explain(src: pd.DataFrame, tgt: pd.DataFrame):
    """src/tgt columns: key, period, value and optionally group. Returns causes, examples, hints."""
    dup_keys = tgt.key[tgt.key.duplicated()].unique()
    tgt_dups = tgt[tgt.key.isin(dup_keys)]
    extra_from_dups = tgt_dups.groupby("key").value.sum() - tgt_dups.groupby("key").value.first()
    tgt1 = tgt.drop_duplicates("key")

    m = src.merge(tgt1, on="key", how="outer", suffixes=("_s", "_t"), indicator=True)
    rows = []
    missing = m[m._merge == "left_only"]
    extra = m[m._merge == "right_only"]
    both = m[m._merge == "both"]
    moved = both[both.period_s != both.period_t]
    same = both[both.period_s == both.period_t]
    differs = same[(same.value_s - same.value_t).abs() > 0.005]

    def add(cause, frame, amount, note=""):
        if len(frame):
            rows.append(dict(cause=cause, rows=len(frame), amount=round(float(amount), 2), note=note))

    add("Duplicated in target", dup_keys, extra_from_dups.sum(), "same key loaded more than once")
    add("Moved period", moved, moved.value_s.sum(), "same row, counted in a different period")
    add("Missing from target", missing, -missing.value_s.sum())
    add("Extra in target", extra, extra.value_t.sum())
    add("Value differs", differs, (differs.value_t - differs.value_s).sum())
    causes = pd.DataFrame(rows)

    hints = []
    if len(dup_keys):
        hints.append(f"{len(dup_keys):,} keys appear more than once in the target. "
                     "Check joins to tables with more than one row per key, such as price or cost history.")
    if len(moved):
        later = (moved.period_t.astype(str) > moved.period_s.astype(str)).mean()   # works for YYYY-MM and dates
        if later > 0.9:
            hints.append(f"{len(moved):,} rows land one period later in the target. "
                         "Usually a date taken from a UTC timestamp instead of the business time zone.")
        else:
            hints.append(f"{len(moved):,} rows are counted in a different period. Check the date rule.")
    if len(missing):
        if "group_s" in missing and missing.group_s.nunique() == 1 and src.group.nunique() > 1:
            g = missing.group_s.iloc[0]
            hints.append(f"All {len(missing):,} missing rows belong to one group: '{g}'. "
                         "Check filters and code values for that group, including spaces and case.")
        last = src.period.max()
        if src.period.nunique() > 1 and (missing.period_s == last).all():
            hints.append(f"All {len(missing):,} missing rows are in the latest period ({last}). "
                         "Usually data entered after the last refresh, or reference data, such as a customer list, "
                             "that hasn't caught up.")
    if len(differs):
        hints.append(f"{len(differs):,} rows have a different value for the same key and period. "
                     "Compare the calculation or the reference data behind it.")
    if len(extra):
        hints.append(f"{len(extra):,} rows exist only in the target. Check for test or deleted records.")

    ex = pd.concat([
        tgt_dups.assign(cause="Duplicated in target").head(5),
        moved.head(5).assign(cause="Moved period"),
        missing.head(5).assign(cause="Missing from target"),
        differs.head(5).assign(cause="Value differs"),
    ], ignore_index=True)
    return causes, ex, hints


def run_check(chk: dict, conns: dict) -> Result:
    grain = chk.get("grain", [])
    src_q = chk.get("source_query", chk.get("source_sql"))
    tgt_q = chk.get("target_query", chk.get("target_sql"))
    s = fetch(conns[chk.get("source_db", "source")], src_q)
    t = fetch(conns[chk.get("target_db", "target")], tgt_q)
    cells = compare(s, t, grain, chk.get("tolerance_pct", 0.01), chk.get("tolerance_abs", 1.0))
    res = Result(chk["name"], grain, cells)
    det = chk.get("detail")
    if det and not res.ok:
        ds = fetch(conns[chk.get("source_db", "source")], det.get("source_query", det.get("source_sql")))
        dt = fetch(conns[chk.get("target_db", "target")], det.get("target_query", det.get("target_sql")))
        res.causes, res.examples, res.hints = explain(ds, dt)
    return res


def run(config: dict, base=".") -> list[Result]:
    conns = {k: connect(v, base) for k, v in config["databases"].items()}
    return [run_check(c, conns) for c in config["checks"]]

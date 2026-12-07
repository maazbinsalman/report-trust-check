import pandas as pd

from trustcheck.engine import compare, explain


def test_compare_flags_only_cells_outside_tolerance():
    s = pd.DataFrame({"month": ["2026-01", "2026-02"], "value": [1000.0, 2000.0]})
    t = pd.DataFrame({"month": ["2026-01", "2026-02"], "value": [1000.4, 2100.0]})
    out = compare(s, t, ["month"], tol_pct=0.01, tol_abs=1.0)
    assert out.ok.tolist() == [True, False]


def test_compare_counts_cells_missing_on_one_side():
    s = pd.DataFrame({"region": ["N", "W"], "value": [5.0, 7.0]})
    t = pd.DataFrame({"region": ["N"], "value": [5.0]})
    out = compare(s, t, ["region"], 0, 0)
    assert out.set_index("region").loc["W", "target"] == 0 and not out.ok.all()


def test_explain_sorts_each_difference_into_a_cause():
    src = pd.DataFrame({"key": [1, 2, 3, 4, 5], "period": ["a", "a", "a", "a", "b"], "value": [10, 20, 30, 40, 50]})
    tgt = pd.DataFrame({"key": [1, 1, 2, 3, 4], "period": ["a", "a", "b", "a", "a"], "value": [10, 10, 20, 31, 40]})
    causes, _, _ = explain(src, tgt)
    c = causes.set_index("cause")
    assert c.loc["Duplicated in target", "rows"] == 1 and c.loc["Duplicated in target", "amount"] == 10
    assert c.loc["Moved period", "rows"] == 1
    assert c.loc["Value differs", "amount"] == 1
    assert c.loc["Missing from target", "amount"] == -50


def test_missing_rows_in_one_group_get_a_hint():
    src = pd.DataFrame({"key": [1, 2, 3], "period": "all", "value": [1, 2, 3], "group": ["N", "W", "W"]})
    tgt = pd.DataFrame({"key": [1], "period": "all", "value": [1], "group": ["N"]})
    _, _, hints = explain(src, tgt)
    assert any("'W'" in h for h in hints)

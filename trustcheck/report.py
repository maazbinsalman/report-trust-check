"""Write the results as an HTML page (to read or email) and an Excel workbook (to dig into)."""
from __future__ import annotations

import html
from datetime import datetime

import pandas as pd

CSS = """
body{margin:0;background:#faf7f2;color:#1f1d1a;font:15px/1.55 "IBM Plex Sans",Inter,system-ui,sans-serif}
.wrap{max-width:980px;margin:0 auto;padding:36px 28px}
h1{font-size:24px;margin:0}h2{font-size:17px;margin:0}
.sub{color:#6b655c;margin-top:4px}
.sum{display:flex;gap:28px;margin:22px 0 6px;padding:14px 0;border-top:1px solid #e3dccf;border-bottom:1px solid #e3dccf}
.sum b{display:block;font-size:26px}.sum span{color:#6b655c;font-size:13px}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;margin-top:10px}
th{text-align:left;font-weight:600;font-size:12.5px;color:#6b655c;border-bottom:1px solid #d9d1c2;padding:7px 8px}
td{padding:7px 8px;border-bottom:1px solid #ebe5da;font-size:14px}
td.n,th.n{text-align:right}
.ok{color:#2f5d50;font-weight:600}.bad{color:#a23b2a;font-weight:600}
.check{margin-top:30px;padding-top:4px}
.hint{background:#f1ebe0;border-radius:6px;padding:10px 12px;margin-top:10px;font-size:14px}
.foot{margin-top:34px;color:#6b655c;font-size:12.5px}
"""


def fmt(v):
    if pd.isna(v):
        return ""
    return f"{v:,.0f}" if abs(v) >= 100 or float(v).is_integer() else f"{v:,.2f}"


def html_report(results, title, subtitle, path, labels=("Source", "Report")):
    n_ok = sum(r.ok for r in results)
    rows = []
    for r in results:
        m, n = r.matched
        status = '<span class="ok">Match</span>' if r.ok else '<span class="bad">Mismatch</span>'
        cause = ", ".join(r.causes.cause) if len(r.causes) else ("" if r.ok else "see below")
        rows.append(f"<tr><td>{html.escape(r.name)}</td><td>{status}</td><td class='n'>{m} of {n}</td>"
                    f"<td class='n'>{fmt(r.cells['diff'].sum())}</td><td>{html.escape(cause)}</td></tr>")
    detail = []
    for r in results:
        if r.ok:
            continue
        bad = r.cells[~r.cells.ok]
        g = [c for c in r.grain] or ["_all"]
        cell_rows = "".join(
            f"<tr><td>{html.escape(' · '.join(str(x[c]) for c in g))}</td><td class='n'>{fmt(x.source)}</td>"
            f"<td class='n'>{fmt(x.target)}</td><td class='n'>{fmt(x['diff'])}</td>"
            f"<td class='n'>{'' if pd.isna(x.diff_pct) else f'{x.diff_pct:+.2f}%'}</td></tr>"
            for _, x in bad.head(8).iterrows())
        more = f"<div class='sub'>and {len(bad) - 8} more</div>" if len(bad) > 8 else ""
        causes = "".join(f"<tr><td>{html.escape(c.cause)}</td><td class='n'>{c.rows:,}</td>"
                         f"<td class='n'>{fmt(c.amount)}</td></tr>" for c in r.causes.itertuples())
        hints = "".join(f"<div class='hint'>{html.escape(h)}</div>" for h in r.hints)
        detail.append(f"""<div class="check"><h2>{html.escape(r.name)}</h2>
<table><tr><th>Cell</th><th class="n">{labels[0]}</th><th class="n">{labels[1]}</th><th class="n">Difference</th><th class="n">%</th></tr>{cell_rows}</table>{more}
{f'<table><tr><th>Cause</th><th class="n">Rows</th><th class="n">Amount involved</th></tr>{causes}</table>' if causes else ''}
{hints}</div>""")
    page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>{CSS}</style></head><body><div class="wrap">
<h1>{html.escape(title)}</h1><div class="sub">{html.escape(subtitle)}</div>
<div class="sum"><div><b>{len(results)}</b><span>checks run</span></div>
<div><b class="ok">{n_ok}</b><span>match</span></div><div><b class="bad">{len(results) - n_ok}</b><span>need attention</span></div></div>
<table><tr><th>Check</th><th>Status</th><th class="n">Cells matching</th><th class="n">Net difference</th><th>What's behind it</th></tr>{''.join(rows)}</table>
{''.join(detail)}
<div class="foot">Run {datetime.now():%d %b %Y %H:%M}. Tolerances are set per check in the config file.</div>
</div></body></html>"""
    path.write_text(page, encoding="utf-8")


def excel_report(results, path):
    with pd.ExcelWriter(path, engine="xlsxwriter") as xw:
        summary = pd.DataFrame([dict(check=r.name, status="Match" if r.ok else "Mismatch",
                                     cells_matching=f"{r.matched[0]} of {r.matched[1]}",
                                     net_difference=round(float(r.cells['diff'].sum()), 2),
                                     causes=", ".join(r.causes.cause) if len(r.causes) else "")
                                for r in results])
        summary.to_excel(xw, "Summary", index=False)
        wb, ws = xw.book, xw.sheets["Summary"]
        ws.set_column(0, 0, 30); ws.set_column(1, 3, 16); ws.set_column(4, 4, 60)
        red = wb.add_format({"font_color": "#a23b2a", "bold": True})
        green = wb.add_format({"font_color": "#2f5d50", "bold": True})
        ws.conditional_format(1, 1, len(summary), 1, {"type": "cell", "criteria": "==", "value": '"Mismatch"', "format": red})
        ws.conditional_format(1, 1, len(summary), 1, {"type": "cell", "criteria": "==", "value": '"Match"', "format": green})
        for i, r in enumerate(results, 1):
            sheet = f"{i}. {r.name}"[:31]
            r.cells.drop(columns=[c for c in ["_all"] if c in r.cells]).to_excel(xw, sheet, index=False)
            if len(r.causes):
                start = len(r.cells) + 3
                r.causes.to_excel(xw, sheet, index=False, startrow=start)
                for j, h in enumerate(r.hints):
                    xw.sheets[sheet].write(start + len(r.causes) + 2 + j, 0, h)
            xw.sheets[sheet].set_column(0, 6, 16)

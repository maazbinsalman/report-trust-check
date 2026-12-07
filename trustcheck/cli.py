"""Command line: python -m trustcheck checks.toml --out output

Exits with code 1 if any check fails, so a scheduler or pipeline can stop or alert.
"""
import argparse
import sys
import tomllib
from pathlib import Path

from .engine import run
from .report import excel_report, html_report


def main(argv=None):
    p = argparse.ArgumentParser(description="Compare a report with its source and explain the differences.")
    p.add_argument("config")
    p.add_argument("--out", default="output")
    p.add_argument("--title", default="Can we trust this number?")
    p.add_argument("--email", action="store_true", help="email the results (settings from environment variables)")
    a = p.parse_args(argv)

    cfg_path = Path(a.config)
    config = tomllib.loads(cfg_path.read_text())
    results = run(config, base=cfg_path.parent)

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = cfg_path.stem
    sub = config.get("title", f"{len(results)} checks from {cfg_path.name}")
    html_report(results, a.title, sub, out / f"{stem}_report.html", tuple(config.get("labels", ["Source", "Report"])))
    excel_report(results, out / f"{stem}_report.xlsx")

    for r in results:
        m, n = r.matched
        print(f"{'MATCH   ' if r.ok else 'MISMATCH'}  {r.name:<28} {m:>3} of {n:<3} cells")
        for c in r.causes.itertuples():
            print(f"            - {c.cause}: {c.rows:,} rows, {c.amount:+,.2f}")
        for h in r.hints:
            print(f"            > {h}")
    print(f"\nReports written to {out}/")
    if a.email:
        from .notify import send
        n_bad = sum(not r.ok for r in results)
        status = "all checks match" if not n_bad else f"{n_bad} of {len(results)} checks need attention"
        send(out / f"{stem}_report.html", out / f"{stem}_report.xlsx", f"{a.title}: {status}")
        print("Results emailed.")
    return 0 if all(r.ok for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())

# Can we trust this number?

A dashboard says sales were $16.7M. The ERP says $16.4M. Someone has to find out why, usually the morning a director asks.

This tool checks a report against its source after every refresh. For each measure it compares the two sides month by month or region by region, and when they don't match it goes down to the rows underneath and says what kind of problem it is: a duplicated row, a date in the wrong month, a missing load or a changed value.

I run checks like this in my own work, after every refresh and during a platform migration. This is a clean rebuild for my portfolio, run on a made-up distributor's data with four problems planted on purpose. Each one is a problem I've met in real reporting work.

![Summary of the report vs source check: 7 checks, 2 match, 5 need attention](images/checks_summary.png)

## What it found

The report showed **$16.73M** of gross sales against **$16.43M** in the ERP, 1.8% too high. Five of seven checks failed. Every difference was traced to one of four causes:

| Problem | How the tool described it | Effect on the report |
| --- | --- | --- |
| **The join to cost history had no date filter.** Nine products changed cost during the period, so their order lines were loaded twice. | 1,943 lines duplicated. "Check joins to tables with more than one row per key, such as price or cost history." | Sales overstated by $305K. Cost of sales was also overstated, and used the wrong cost on 1,095 lines. |
| **The report took the order date from the UTC timestamp,** but the business day is US Eastern. | 606 lines moved one month later. "Usually a date taken from a UTC timestamp instead of the business time zone." | $116K counted in the wrong month. 16 of 18 months had the wrong order count. |
| **West's returns never loaded.** The filter looked for region `'W'`, but West is stored as `'W '`, with a trailing space. | 578 returns missing, "all in one group: 'W'". | Returns understated by $64.8K, 20% of the total. |
| **The refresh ran at 6 pm on the last day.** | 25 lines missing, "all in the latest period". | June 2026 short by $3.3K. |

Two checks passed: the customer count in the model, and products sold in 2025. A passing check is worth showing too. It tells you which numbers you can stop worrying about.

## The same tool for a platform migration

Before switching a report to a new platform, every KPI should come out the same on both sides. Here the old model is checked against its rebuild on the new platform:

![Migration parity check: 92 of 93 KPI cells match; active customers in June 2026 differ by 21](images/migration_report.png)

**92 of 93 KPI cells matched.** The one that didn't was active customers in June 2026, down 21 on the new platform. The rebuilt model counts customers through an inner join to the customer list, and that list was extracted mid-June, so 21 brand-new customers drop out. This is the kind of difference that's easy to miss when only the totals are compared, and the reason I check every KPI by month.

## Checking the live Power BI model

A warehouse table can be right while the report is still wrong, because measures, filters and relationships in the model change the number. So the report side of a check can be the **published Power BI semantic model itself**, queried with DAX through the Power BI REST API:

```toml
[databases]
source = "warehouse.db"
target = { type = "powerbi", wait_for_refresh = true }

[[checks]]
name = "Total sales by month"
grain = ["month"]
source_query = "SELECT strftime('%Y-%m', sale_date) AS month, SUM(net_amount) AS value FROM fact_sales GROUP BY 1"
target_query = """EVALUATE SELECTCOLUMNS(SUMMARIZECOLUMNS('Calendar'[Year Month], "v", [Total Sales]),
                  "month", 'Calendar'[Year Month], "value", [v])"""
```

Before reading a single number, it checks the model's latest refresh. If a refresh is still running, it waits. If the refresh failed, it stops, because checking numbers from a failed refresh only produces false alarms. It signs in with a service principal, and every setting comes from environment variables, not the code. The full example is in [`examples/powerbi_checks.toml`](examples/powerbi_checks.toml).

The public demo can't call a private Power BI tenant, so it runs on SQLite. The Power BI connection is tested against recorded API responses.

## How it works

1. **Each check is one measure, written twice.** It's defined once as the source system would calculate it, and once as the report does. The checks live in a plain config file ([`checks.toml`](checks.toml)), so adding a measure doesn't need new code.
2. **Compare cell by cell, with a tolerance.** Each month, region or total passes if the two sides agree within a set percentage or amount. That keeps rounding from causing false alarms.
3. **Explain, don't just flag.** When a check fails, the tool compares the rows underneath, key by key, and sorts every difference into one of five causes:
    - duplicated in the report
    - moved to a different period
    - missing from the report
    - extra in the report
    - value differs

   It then adds a plain hint about where to look.
4. **Report it, and say so when it matters:**
    - **An HTML page** to read, which can also go out as the body of an email (`--email`).
    - **An Excel workbook** with one sheet per check, for digging in.

   The run also exits with an error code if anything fails, so a scheduler can hold the dashboard update or send an alert.

## Run it yourself

```bash
pip install -r requirements.txt
python demo/make_demo_data.py --out demo_data             # builds the made-up ERP and report databases
python -m trustcheck checks.toml --out output              # report vs source
python -m trustcheck migration.toml --out output           # old platform vs new platform
python -m pytest tests                                     # unit tests, including the Power BI connection
```

The demo uses SQLite so it runs anywhere. The engine reads standard SQL through a database connection, so pointing it at SQL Server, Snowflake or Fabric means changing the connection, not the checks.

## In a real setup I'd add

- **Run it right after each refresh.** It should run on the same schedule as the refresh, and stop the dashboard update if a critical check fails.
- **Keep a history of results.** That way a slow drift shows up before it becomes a big gap.
- **Record known differences with a reason,** such as a manual adjustment agreed with finance, so the report only flags new ones.
- **Agree each measure's definition with the people who use it** before writing either query. Most mismatches start as two people meaning different things by "sales".

## About the data

All data in this project is made up, generated by [`demo/make_demo_data.py`](demo/make_demo_data.py). Halden Supply is fictional. No code or data from any employer is used.

## Files

| Path | What's in it |
| --- | --- |
| [`trustcheck/engine.py`](trustcheck/engine.py) | Runs the paired queries, compares cells and explains differences |
| [`trustcheck/powerbi.py`](trustcheck/powerbi.py) | Reads a published Power BI model with DAX, after checking its refresh |
| [`trustcheck/report.py`](trustcheck/report.py), [`notify.py`](trustcheck/notify.py) | HTML and Excel output, and the email |
| [`checks.toml`](checks.toml), [`migration.toml`](migration.toml) | The demo checks, as SQL |
| [`examples/powerbi_checks.toml`](examples/powerbi_checks.toml) | Checks against a live Power BI model, with DAX |
| [`demo/make_demo_data.py`](demo/make_demo_data.py) | The made-up data, with the four planted problems explained |
| [`tests/`](tests/test_engine.py) | Unit tests |

---

**Maaz Bin Salman**, Senior Data Analyst · [Portfolio](https://maazbinsalman.github.io) · [LinkedIn](https://www.linkedin.com/in/maazbinsalman/)

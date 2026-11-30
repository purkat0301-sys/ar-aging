> **Chasing late payers? Get the aging report from the two CSV files you already have.**
> ar-aging turns an invoice list and a payments list into accounts-receivable aging per customer as of any date, as a table, JSON or an **Excel workbook with live formulas**, plus reminder drafts you can edit and send yourself. Zero dependencies.

<div align="center">

# ar-aging

**Accounts-receivable aging from CSV, checked against two other engines.**

[![CI](https://github.com/purkat0301-sys/ar-aging/actions/workflows/ci.yml/badge.svg)](https://github.com/purkat0301-sys/ar-aging/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB.svg)](pyproject.toml)
[![Dependencies: 0](https://img.shields.io/badge/dependencies-0-brightgreen.svg)](pyproject.toml)

<img src="docs/summary.svg" alt="ar-aging printing a customer by age-bucket table for a made-up ledger" width="900">

<sub>Real output on the made-up files in <a href="examples">examples/</a>, made with <a href="https://github.com/purkat0301-sys/readme-shots">readme-shots</a>.</sub>

</div>

---

## Why

Most small businesses can export invoices and bank receipts, but the aging report lives in an accounting package they do not use, or in a spreadsheet someone rebuilds every month. The rules are simple and easy to get subtly wrong: a payment received after the report date must not count, a credit note offsets, currencies must not be added together, and a customer written two ways is one customer.

## Quick start

```bash
pip install git+https://github.com/purkat0301-sys/ar-aging

ar-aging invoices.csv --payments payments.csv --as-of 2027-03-31
ar-aging invoices.csv --payments payments.csv --as-of 2027-03-31 --detail --format csv
ar-aging invoices.csv --payments payments.csv --as-of 2027-03-31 --format xlsx --out aging.xlsx
ar-aging invoices.csv --payments payments.csv --as-of 2027-03-31 --reminders drafts/
ar-aging invoices.csv --payments payments.csv --as-of 2027-03-31 --allocate oldest
```

The invoice file needs an invoice number, customer, due date and amount; issue date and currency are optional. Column names are matched by common aliases (`Number`, `Client`, `Due`, `Total`, ...); name a column yourself with `--map customer=Buyer` (and `payments.invoice=Ref` for the payments file). The delimiter (comma, semicolon, tab) is detected; use `--date-format %d.%m.%Y` and `--decimal-comma` for European exports.

## What it does

- **Open amount** = invoice amount minus payments dated on or before `--as-of`. Invoices issued after that date are left out, so you can rebuild last quarter's report.
- **Buckets** from `--buckets 30,60,90` (default): `Current` (not yet due), `1-30`, `31-60`, `61-90`, `90+` days past due. `--by issue` counts from the issue date.
- Credit notes and overpayments stay in the bucket of their age and reduce it. Currencies are never mixed: each gets its own total row. Customers that differ only in capital letters are one customer.
- **Unapplied payments**: a payment row with a `customer` but no invoice number is cash on account. The summary gains `unapplied` and `net` columns, so a customer who paid without a reference is not chased for the full amount. `--allocate oldest` applies that cash to the customer's oldest-due open invoices instead ([example](examples/summary_unapplied.md) / [allocated](examples/summary_allocated.md)).
- **Workbook** (`--format xlsx`): a `Detail` sheet (open amount, days, bucket as formulas) and a `Summary` sheet (customer by bucket as formulas) on one yellow input cell, the as-of date. Change it and the whole report recalculates. Payments are applied as of the date the file was made.
- **Reminder drafts** (`--reminders DIR`): one text file per customer with overdue invoices, from a template you can replace (`--template`). Nothing is sent; you copy the text where you want it.
- Warnings go to stderr: invoice due before it was issued, payment for an unknown invoice, unapplied cash for a customer you are drafting a reminder for. Exit codes: `0` ok, `2` bad input.

<div align="center"><img src="docs/detail.svg" alt="ar-aging listing every open invoice with its age and bucket" width="900"></div>

## What was measured

[docs/EVAL.md](docs/EVAL.md) has the numbers. Nothing is labelled by hand.

- **LibreOffice** recalculated 500 random workbooks (written without cached values; 49,228 cells) and **0 cells differed**.
- **SQLite** recomputed the bucket totals of 20,000 random ledgers from the raw rows in integer cents: **0 differed**.
- The same ledger written in three CSV dialects (ISO, European with decimal commas, tab-separated) gave the same report in **1,000 of 1,000** cases.
- **SQLite** window functions recomputed oldest-first allocation of unapplied cash for 20,000 random ledgers: **0 differed** in open amounts or cash left over.
- The harness is not blind: a deliberate off-by-one in the bucket boundary was flagged in 133 of 1,000 ledgers (SQLite) and 11 of 100 workbooks (LibreOffice); allocating by issue date instead of due date was flagged in 192 of 1,000.
- No check found a bug in the aging rules, which is what a correct tool gives and also what shared assumptions give; EVAL.md says so. 57 unit tests, on Python 3.10 to 3.13.

## Limits

- It uses the common convention (days past the due date). Month-end cut-offs, business days and company-specific buckets are not implemented.
- Payments are matched by invoice number, or by customer name for unapplied cash. Bank-statement matching is out of scope (see [recon-kit](https://github.com/purkat0301-sys/recon-kit) for matching). The Excel workbook does not show unapplied cash yet; use `--allocate oldest` before `--format xlsx` to put it into the invoices.
- The workbook's payments column is a value, not a formula; changing the as-of date there does not re-apply payments by date.
- Amounts are read as plain decimals; there is no currency conversion.
- Reminder text is a plain draft, not legal advice or a dunning policy.

## Compared with other options

- Accounting packages (QuickBooks, Xero, ERPNext and others) produce this report from their own ledger; this tool is for people who only have exports. Not run.
- A GitHub search on 2026-11-29 for accounts-receivable aging found mostly dashboards, SQL notebooks and small scripts with little or no use; none was run.

## Prefer a ready-made spreadsheet?

If you would rather fill in a spreadsheet than run a script, the paid *Invoice & Payment Reconciliation Workbook* matches bank payments to invoices and shows paid, partly paid, overdue and unapplied cash, with an aging view: [purkat.gumroad.com/l/bxrtlz](https://purkat.gumroad.com/l/bxrtlz) ($5.99). It was built and tested in LibreOffice and has not yet been opened in real Excel or Google Sheets; it uses `MAXIFS` (needs Excel 2019/365 or LibreOffice). This tool is free and complete without it.

## Develop

```bash
python -m pip install -r requirements-dev.txt -e .
python -m pytest
```

`eval/` needs LibreOffice (`soffice` on the PATH) for the workbook check and is not run in CI. Dependencies are pinned in `requirements-dev.txt`, and the workflow actions are pinned to commit SHAs. Plan: [ROADMAP.md](ROADMAP.md). Changes: [CHANGELOG.md](CHANGELOG.md).

## License

MIT, see [LICENSE](LICENSE).

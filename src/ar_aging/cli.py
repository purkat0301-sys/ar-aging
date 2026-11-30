"""Command line: ar-aging invoices.csv [--payments payments.csv] --as-of YYYY-MM-DD"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

from . import __version__
from .core import InputError, age, allocate_oldest, load, parse_edges
from .report import detail_table, reminders, table, to_csv, to_json, to_md, workbook
from .xlsxw import write_xlsx


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ar-aging", description="Accounts-receivable aging from an invoice CSV and an optional payments CSV.")
    p.add_argument("invoices", type=Path, help="CSV with invoice number, customer, due date, amount (issue date and currency optional)")
    p.add_argument("--payments", type=Path, metavar="CSV", help="CSV with invoice number, amount (and date); payments after --as-of are ignored")
    p.add_argument("--as-of", metavar="YYYY-MM-DD", help="report date (default: today)")
    p.add_argument("--buckets", default="30,60,90", help="upper bounds of the past-due buckets in days (default 30,60,90)")
    p.add_argument("--by", choices=["due", "issue"], default="due", help="count age from the due date (default) or the issue date")
    p.add_argument("--format", choices=["md", "csv", "json", "xlsx"], default="md")
    p.add_argument("--detail", action="store_true", help="list every open invoice instead of the customer summary (md, csv)")
    p.add_argument("--out", type=Path, metavar="FILE", help="write here instead of stdout (required for xlsx)")
    p.add_argument("--reminders", type=Path, metavar="DIR", help="write one reminder draft (text file) per customer with overdue invoices; nothing is sent")
    p.add_argument("--template", type=Path, metavar="FILE", help="reminder text; fields {customer} {as_of} {lines} {total} {currency}")
    p.add_argument("--date-format", metavar="FMT", help="strptime format of the dates, for example %%d.%%m.%%Y (default ISO)")
    p.add_argument("--decimal-comma", action="store_true", help="amounts like 1.234,56")
    p.add_argument("--map", action="append", default=[], metavar="FIELD=COLUMN", help="name a column, for example customer=Client or payments.invoice=Ref")
    p.add_argument("--allocate", choices=["none", "oldest"], default="none",
                   help="payments with no invoice number but a customer: keep as unapplied cash (none, default) "
                        "or apply to that customer's oldest open invoices first (oldest)")
    p.add_argument("--include-zero", action="store_true", help="also list invoices with nothing open")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        as_of = dt.date.fromisoformat(a.as_of) if a.as_of else dt.date.today()
        edges = parse_edges(a.buckets)
        mapping = {}
        for m in a.map:
            if "=" not in m:
                raise InputError(f"--map needs FIELD=COLUMN, got {m!r}")
            k, v = m.split("=", 1)
            mapping[k.strip()] = v.strip()
        read = lambda p: p.read_text(encoding="utf-8-sig", errors="replace")
        ledger = load(read(a.invoices), read(a.payments) if a.payments else None, as_of, date_format=a.date_format, decimal_comma=a.decimal_comma, mapping=mapping)
        if a.allocate == "oldest":
            allocate_oldest(ledger, as_of)
        items = age(ledger, as_of, edges, a.by, a.include_zero)
        if a.reminders and a.by != "due":
            raise InputError("--reminders needs --by due")
        template = a.template.read_text(encoding="utf-8") if a.template else None
    except (InputError, ValueError, OSError) as exc:
        print(f"ar-aging: {exc}", file=sys.stderr)
        return 2
    for w in ledger.warnings:
        print(f"warning: {w}", file=sys.stderr)
    if a.format == "xlsx":
        if not a.out:
            print("ar-aging: --out FILE is required for xlsx", file=sys.stderr)
            return 2
        write_xlsx(a.out, workbook(items, edges, as_of, a.by))
        print(f"wrote {a.out}", file=sys.stderr)
        text = None
    elif a.format == "json":
        text = to_json(items, edges, as_of, a.by, ledger.warnings, ledger)
    else:
        header, rows = detail_table(items, edges) if a.detail else table(items, edges, ledger)
        text = to_csv(header, rows) if a.format == "csv" else f"Aging as of {as_of.isoformat()} (age counted from the {a.by} date)\n\n" + to_md(header, rows) + "\n"
    if text is not None:
        if a.out:
            a.out.write_text(text, encoding="utf-8")
        else:
            sys.stdout.write(text)
    if a.reminders:
        for (c, folded), amt in ledger.unapplied_by_customer().items():
            who = next(u.customer for u in ledger.unapplied if u.currency == c and u.customer.casefold() == folded)
            money_text = f"{amt:.2f} {c}" if c else f"{amt:.2f}"
            print(f"warning: {who} has {money_text} of unapplied payments; check before sending a reminder "
                  "(or use --allocate oldest)", file=sys.stderr)
        try:
            files = reminders(items, as_of, template)
            a.reminders.mkdir(parents=True, exist_ok=True)
            for name, body in files.items():
                (a.reminders / name).write_text(body, encoding="utf-8")
        except (KeyError, IndexError, ValueError, OSError) as exc:
            print(f"ar-aging: cannot write reminders: {exc!r}", file=sys.stderr)
            return 2
        print(f"wrote {len(files)} reminder draft(s) to {a.reminders}", file=sys.stderr)
    return 0

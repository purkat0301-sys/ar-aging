"""Renderers for the aging report: text tables, JSON, an Excel workbook with live formulas, reminder drafts."""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import re
from decimal import Decimal

from .core import Item, Ledger, bucket_labels, summarize
from .xlsxw import Cell, Formula

EXCEL_EPOCH = dt.date(1899, 12, 30)


def labels(edges: list[int]) -> list[str]:
    out = ["Current"]
    lo = 1
    for e in edges:
        out.append(f"{lo}-{e} days")
        lo = e + 1
    out.append(f"{edges[-1]}+ days")
    return out


def cur(c: str) -> str:
    return c or "-"


def groups(items: list[Item], n: int, extra: dict[tuple[str, str], str] | None = None) -> list[tuple[str, str, list[Decimal]]]:
    """(currency, customer, amounts per bucket); customers are matched ignoring case, like a spreadsheet does.

    `extra` maps (currency, casefolded customer) -> spelling for customers that must get a row even
    without open invoices (customers with unapplied cash)."""
    spellings: dict[tuple[str, str], set[str]] = {}
    sums: dict[tuple[str, str], list[Decimal]] = {}
    for it in items:
        key = (it.inv.currency, it.inv.customer.casefold())
        spellings.setdefault(key, set()).add(it.inv.customer)
        row = sums.setdefault(key, [Decimal(0)] * n)
        row[it.bucket] = row[it.bucket] + it.inv.open
    for key, name in (extra or {}).items():
        spellings.setdefault(key, set()).add(name)
        sums.setdefault(key, [Decimal(0)] * n)
    return [(k[0], min(spellings[k]), v) for k, v in sorted(sums.items(), key=lambda kv: (kv[0][0], kv[0][1]))]


def money(d: Decimal) -> str:
    return f"{d:.2f}"


def unapplied_rows(ledger: Ledger | None) -> tuple[dict[tuple[str, str], Decimal], dict[tuple[str, str], str]]:
    """Unapplied cash per (currency, casefolded customer), and a spelling for each."""
    if ledger is None:
        return {}, {}
    amounts = ledger.unapplied_by_customer()
    names = {}
    for u in ledger.unapplied:
        names.setdefault((u.currency, u.customer.casefold()), u.customer)
    return amounts, {k: names[k] for k in amounts}


def table(items: list[Item], edges: list[int], ledger: Ledger | None = None) -> tuple[list[str], list[list[str]]]:
    """Summary per customer. With unapplied cash in `ledger`, adds `unapplied` (as a negative amount) and `net`."""
    labs = labels(edges)
    unapplied, names = unapplied_rows(ledger)
    show = bool(unapplied)
    header = ["customer", "currency"] + labs + ["total", "overdue"] + (["unapplied", "net"] if show else [])
    rows = []
    totals: dict[str, list[Decimal]] = {}
    width = len(labs) + (4 if show else 2)
    for c, name, amounts in groups(items, len(labs), names):
        tot = sum(amounts, Decimal(0))
        row = [name, cur(c)] + [money(a) for a in amounts] + [money(tot), money(tot - amounts[0])]
        un = -unapplied.get((c, name.casefold()), Decimal(0))
        if show:
            row += [money(un), money(tot + un)]
        rows.append(row)
        t = totals.setdefault(c, [Decimal(0)] * width)
        for i, a in enumerate(amounts):
            t[i] += a
        t[len(labs)] += tot
        t[len(labs) + 1] += tot - amounts[0]
        if show:
            t[len(labs) + 2] += un
            t[len(labs) + 3] += tot + un
    for c, t in totals.items():
        rows.append(["TOTAL", cur(c)] + [money(a) for a in t])
    return header, rows


def detail_table(items: list[Item], edges: list[int]) -> tuple[list[str], list[list[str]]]:
    labs = labels(edges)
    header = ["invoice", "customer", "currency", "issue_date", "due_date", "amount", "paid", "open", "days", "bucket"]
    rows = [[i.inv.invoice, i.inv.customer, cur(i.inv.currency), i.inv.issue.isoformat(), i.inv.due.isoformat(), money(i.inv.amount), money(i.inv.paid), money(i.inv.open), str(i.days), labs[i.bucket]] for i in items]
    if any(i.inv.allocated for i in items):
        header.append("allocated")
        for r, i in zip(rows, items):
            r.append(money(i.inv.allocated))
    return header, rows


def to_csv(header: list[str], rows: list[list[str]]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    w.writerows(rows)
    return buf.getvalue()


def to_md(header: list[str], rows: list[list[str]]) -> str:
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---:" if i >= 2 else "---" for i, _ in enumerate(header)) + "|"]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(out)


def to_json(items: list[Item], edges: list[int], as_of: dt.date, by: str, warnings: list[str], ledger: Ledger | None = None) -> str:
    labs = labels(edges)
    unapplied, names = unapplied_rows(ledger)
    customers = []
    for c, n, amts in groups(items, len(labs), names):
        row = {"customer": n, "currency": c, "buckets": {l: money(a) for l, a in zip(labs, amts)}, "total": money(sum(amts, Decimal(0)))}
        if unapplied:
            un = unapplied.get((c, n.casefold()), Decimal(0))
            row["unapplied"] = money(-un)
            row["net"] = money(sum(amts, Decimal(0)) - un)
        customers.append(row)
    out = {
        "as_of": as_of.isoformat(), "age_from": by, "buckets": labs, "warnings": warnings,
        "customers": customers,
        "invoices": [{"invoice": i.inv.invoice, "customer": i.inv.customer, "currency": i.inv.currency, "issue_date": i.inv.issue.isoformat(), "due_date": i.inv.due.isoformat(), "amount": money(i.inv.amount), "paid": money(i.inv.paid), "open": money(i.inv.open), "days": i.days, "bucket": labs[i.bucket]} | ({"allocated": money(i.inv.allocated)} if i.inv.allocated else {}) for i in items],
    }
    if ledger is not None and ledger.unapplied:
        out["unapplied_payments"] = [{"customer": u.customer, "currency": u.currency, "date": u.date.isoformat() if u.date else None,
                                      "received": money(u.received), "unapplied": money(u.amount), "payments_line": u.line} for u in ledger.unapplied]
    return json.dumps(out, indent=2) + "\n"


def serial(d: dt.date) -> int:
    return (d - EXCEL_EPOCH).days


def workbook(items: list[Item], edges: list[int], as_of: dt.date, by: str, cached: bool = True) -> list[dict]:
    labs = labels(edges)
    c = (lambda v: v) if cached else (lambda v: None)
    n = len(items)
    last = n + 1
    age_from = "E" if by == "due" else "D"
    # nested IF for the bucket label
    expr = f'"{labs[-1]}"'
    for e, lab in reversed(list(zip(edges, labs[1:]))):
        expr = f'IF(I{{r}}<={e},"{lab}",{expr})'
    bucket_formula = 'IF(I{r}<=0,"Current",' + expr + ")"
    det = [[Cell(h, "bold") for h in ["Invoice", "Customer", "Currency", "Issue date", "Due date", "Amount", "Paid", "Open", "Days", "Bucket"]]]
    for k, it in enumerate(items, 2):
        det.append([
            it.inv.invoice, it.inv.customer, cur(it.inv.currency), Cell(serial(it.inv.issue), "date"), Cell(serial(it.inv.due), "date"),
            Cell(float(it.inv.amount), "money"), Cell(float(it.inv.paid), "money"),
            Cell(Formula(f"F{k}-G{k}", c(float(it.inv.open))), "money"),
            Cell(Formula(f"Summary!$B$1-{age_from}{k}", c(it.days)), "int"),
            Formula(bucket_formula.format(r=k), c(labs[it.bucket])),
        ])
    gs = groups(items, len(labs))
    summ: list[list] = [["As-of date", Cell(serial(as_of), "input_date"), f"Age is counted from the {'due' if by == 'due' else 'issue'} date"], [None], [Cell(h, "bold") for h in ["Customer", "Currency"] + labs + ["Total", "Overdue"]]]
    first_row = 4
    rng = lambda col: f"Detail!${col}$2:${col}${last}"
    for r, (cc, name, amounts) in enumerate(gs, first_row):
        row = [name, cur(cc)]
        for j, lab in enumerate(labs):
            col = chr(ord("C") + j)
            f = f"SUMPRODUCT(({rng('B')}=$A{r})*({rng('C')}=$B{r})*({rng('J')}={col}$3)*{rng('H')})"
            row.append(Cell(Formula(f, c(float(amounts[j]))), "money"))
        tcol = chr(ord("C") + len(labs))
        ocol = chr(ord("C") + len(labs) + 1)
        total = sum(amounts, Decimal(0))
        row.append(Cell(Formula(f"SUM(C{r}:{chr(ord('C') + len(labs) - 1)}{r})", c(float(total))), "money_bold"))
        row.append(Cell(Formula(f"{tcol}{r}-C{r}", c(float(total - amounts[0]))), "money"))
        summ.append(row)
    if gs:
        r1, r2 = first_row, first_row + len(gs) - 1
        tr = r2 + 2
        trow: list = [Cell("TOTAL (all currencies added; use one currency per file)" if len({g[0] for g in gs}) > 1 else "TOTAL", "bold"), None]
        for j in range(len(labs) + 2):
            col = chr(ord("C") + j)
            tot = [sum(g[2][j] for g in gs)] if j < len(labs) else None
            if j < len(labs):
                val = float(sum(g[2][j] for g in gs))
            elif j == len(labs):
                val = float(sum(sum(g[2], Decimal(0)) for g in gs))
            else:
                val = float(sum(sum(g[2], Decimal(0)) - g[2][0] for g in gs))
            trow.append(Cell(Formula(f"SUM({col}{r1}:{col}{r2})", c(val)), "money_bold"))
        summ.append([None])
        summ.append(trow)
    return [
        {"name": "Summary", "rows": summ, "widths": [30, 10] + [15] * (len(labs) + 2)},
        {"name": "Detail", "rows": det, "widths": [14, 28, 9, 12, 12, 14, 14, 14, 8, 14], "freeze_row": 1},
    ]


DEFAULT_TEMPLATE = """Subject: Overdue invoices - {customer}

Dear {customer},

Our records show that the following invoices were still open on {as_of}:

{lines}

Total overdue: {total} {currency}

If you have already paid, please ignore this note and send us the payment date. If something is wrong with an invoice, tell us which one and why.

Kind regards
"""


def reminders(items: list[Item], as_of: dt.date, template: str | None = None) -> dict[str, str]:
    tpl = template or DEFAULT_TEMPLATE
    by: dict[tuple[str, str], list[Item]] = {}
    spell: dict[tuple[str, str], set[str]] = {}
    for it in items:
        if it.days > 0 and it.inv.open > 0:
            key = (it.inv.currency, it.inv.customer.casefold())
            spell.setdefault(key, set()).add(it.inv.customer)
            by.setdefault(key, []).append(it)
    out = {}
    for (ccy, _), lst in sorted(by.items()):
        name = min(spell[(ccy, _)])
        lines = "\n".join(f"- {i.inv.invoice}: due {i.inv.due.isoformat()}, {i.days} days overdue, open {money(i.inv.open)}" for i in lst)
        total = sum((i.inv.open for i in lst), Decimal(0))
        text = tpl.format(customer=name, as_of=as_of.isoformat(), lines=lines, total=money(total), currency=ccy or "")
        slug = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "customer"
        fname = f"{slug}{'_' + ccy if ccy else ''}.txt"
        out[fname] = text
    return out

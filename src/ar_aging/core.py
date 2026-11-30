"""Accounts-receivable aging.

Open amount of an invoice = amount - payments dated on or before the as-of date.
Invoices issued after the as-of date are left out.
A payment with no (or an unknown) invoice number but a customer is unapplied cash for that customer;
with allocate="oldest" it is applied to the customer's oldest open invoices in the same currency. The age is as_of - due_date ("due") or as_of - issue_date ("issue").
Money is handled with Decimal and never mixed across currencies.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

ALIASES = {
    "invoice": ["invoice", "invoice_no", "invoice_number", "number", "id", "doc", "document"],
    "customer": ["customer", "client", "name", "buyer", "debtor"],
    "issue_date": ["issue_date", "invoice_date", "date", "issued", "issue"],
    "due_date": ["due_date", "due", "payment_due", "maturity"],
    "amount": ["amount", "total", "gross", "gross_amount", "invoice_amount"],
    "currency": ["currency", "ccy", "cur"],
}
PAY_ALIASES = {
    "invoice": ["invoice", "invoice_no", "invoice_number", "number", "id", "doc", "document"],
    "date": ["date", "paid_on", "payment_date", "received"],
    "amount": ["amount", "paid", "payment", "received_amount"],
    "customer": ["customer", "client", "name", "payer", "debtor"],
    "currency": ["currency", "ccy", "cur"],
}


class InputError(ValueError):
    pass


def _norm(h: str) -> str:
    return "_".join(h.strip().lower().replace("-", " ").split())


def find_columns(header: list[str], aliases: dict[str, list[str]], overrides: dict[str, str], required: list[str]) -> dict[str, int]:
    norm = [_norm(h) for h in header]
    cols: dict[str, int] = {}
    for key, names in aliases.items():
        if key in overrides:
            want = _norm(overrides[key])
            if want not in norm:
                raise InputError(f"column '{overrides[key]}' (for {key}) is not in the header: {', '.join(header)}")
            cols[key] = norm.index(want)
            continue
        for n in names:
            if n in norm:
                cols[key] = norm.index(n)
                break
    missing = [k for k in required if k not in cols]
    if missing:
        raise InputError(f"cannot find column(s) {', '.join(missing)}; header is: {', '.join(header)} (use --map name=Column)")
    return cols


def parse_amount(text: str, decimal_comma: bool) -> Decimal:
    t = text.strip().replace("\u00a0", "").replace(" ", "")
    neg = t.startswith("(") and t.endswith(")")
    t = t.strip("()")
    if decimal_comma:
        t = t.replace(".", "").replace(",", ".")
    else:
        t = t.replace(",", "")
    try:
        v = Decimal(t)
    except InvalidOperation:
        raise InputError(f"not a number: {text!r}") from None
    return -v if neg else v


def parse_date(text: str, fmt: str | None) -> dt.date:
    t = text.strip()
    try:
        return dt.datetime.strptime(t, fmt).date() if fmt else dt.date.fromisoformat(t[:10])
    except ValueError:
        raise InputError(f"not a date ({fmt or 'YYYY-MM-DD'}): {text!r}") from None


@dataclass
class Invoice:
    invoice: str
    customer: str
    currency: str
    issue: dt.date
    due: dt.date
    amount: Decimal
    paid: Decimal = Decimal(0)
    line: int = 0
    allocated: Decimal = Decimal(0)  # part of `paid` that came from unapplied cash (allocate="oldest")

    @property
    def open(self) -> Decimal:
        return self.amount - self.paid


@dataclass
class Unapplied:
    customer: str
    currency: str
    amount: Decimal          # still unapplied
    received: Decimal        # as received
    date: dt.date | None
    line: int


@dataclass
class Ledger:
    invoices: list[Invoice] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    unapplied: list[Unapplied] = field(default_factory=list)

    def unapplied_by_customer(self) -> dict[tuple[str, str], Decimal]:
        """(currency, casefolded customer) -> unapplied amount still open."""
        out: dict[tuple[str, str], Decimal] = {}
        for u in self.unapplied:
            if u.amount:
                key = (u.currency, u.customer.casefold())
                out[key] = out.get(key, Decimal(0)) + u.amount
        return out


def read_rows(text: str) -> tuple[list[str], list[list[str]]]:
    sample = text[:4096]
    delim = ";" if sample.count(";") > sample.count(",") else ("\t" if sample.count("\t") > sample.count(",") else ",")
    rows = [r for r in csv.reader(io.StringIO(text.lstrip("\ufeff")), delimiter=delim) if any(c.strip() for c in r)]
    if not rows:
        raise InputError("the file is empty")
    return rows[0], rows[1:]


def load(invoices_text: str, payments_text: str | None = None, as_of: dt.date | None = None, *, date_format: str | None = None,
         decimal_comma: bool = False, mapping: dict[str, str] | None = None) -> Ledger:
    mapping = mapping or {}
    ledger = Ledger()
    header, rows = read_rows(invoices_text)
    cols = find_columns(header, ALIASES, mapping, ["invoice", "customer", "due_date", "amount"])
    by_id: dict[str, Invoice] = {}
    for n, row in enumerate(rows, 2):
        def cell(k):
            i = cols.get(k)
            return row[i].strip() if i is not None and i < len(row) else ""
        if not cell("invoice"):
            raise InputError(f"line {n}: the invoice number is empty")
        try:
            due = parse_date(cell("due_date"), date_format)
            issue = parse_date(cell("issue_date"), date_format) if cell("issue_date") else due
            amount = parse_amount(cell("amount"), decimal_comma)
        except InputError as exc:
            raise InputError(f"line {n}: {exc}") from None
        inv = Invoice(cell("invoice"), cell("customer") or "(no customer)", cell("currency").upper(), issue, due, amount, line=n)
        if inv.invoice in by_id:
            raise InputError(f"line {n}: invoice number {inv.invoice!r} appears twice (first on line {by_id[inv.invoice].line})")
        if due < issue:
            ledger.warnings.append(f"line {n}: invoice {inv.invoice} is due before it was issued")
        by_id[inv.invoice] = inv
    if payments_text:
        h2, rows2 = read_rows(payments_text)
        pc = find_columns(h2, PAY_ALIASES, {k.split(".", 1)[1]: v for k, v in mapping.items() if k.startswith("payments.")}, ["invoice", "amount"])
        for n, row in enumerate(rows2, 2):
            def pcell(k):
                i = pc.get(k)
                return row[i].strip() if i is not None and i < len(row) else ""
            try:
                amt = parse_amount(pcell("amount"), decimal_comma)
                when = parse_date(pcell("date"), date_format) if pcell("date") else None
            except InputError as exc:
                raise InputError(f"payments line {n}: {exc}") from None
            if as_of is not None and when is not None and when > as_of:
                continue  # not yet received on the as-of date
            inv = by_id.get(pcell("invoice"))
            if inv is None:
                who = pcell("customer")
                if not who:
                    what = f"invoice {pcell('invoice')!r} is not in the invoice file" if pcell("invoice") else "no invoice number and no customer"
                    ledger.warnings.append(f"payments line {n}: {what}; payment of {amt} ignored")
                    continue
                ccy = pcell("currency").upper()
                if not ccy:
                    known = {i.currency for i in by_id.values() if i.customer.casefold() == who.casefold()}
                    if len(known) == 1:
                        ccy = known.pop()
                    elif known:
                        ledger.warnings.append(f"payments line {n}: {who} has invoices in {', '.join(sorted(known))}; add a currency column; payment of {amt} ignored")
                        continue
                if pcell("invoice"):
                    ledger.warnings.append(f"payments line {n}: invoice {pcell('invoice')!r} is not in the invoice file; {amt} kept as unapplied cash of {who}")
                ledger.unapplied.append(Unapplied(who, ccy, amt, amt, when, n))
                continue
            inv.paid += amt
    ledger.invoices = list(by_id.values())
    return ledger


def allocate_oldest(ledger: Ledger, as_of: dt.date) -> None:
    """Apply each customer's unapplied cash to their open invoices, oldest due date first.

    Only invoices issued on or before as_of with a positive open amount, in the same currency
    and for the same customer (ignoring case), receive cash. What is left stays unapplied.
    """
    for u in sorted(ledger.unapplied, key=lambda u: (u.date or dt.date.min, u.line)):
        if u.amount <= 0:
            continue
        targets = sorted((i for i in ledger.invoices if i.customer.casefold() == u.customer.casefold()
                          and i.currency == u.currency and i.issue <= as_of and i.open > 0),
                         key=lambda i: (i.due, i.issue, i.invoice))
        for inv in targets:
            if u.amount <= 0:
                break
            take = min(inv.open, u.amount)
            inv.paid += take
            inv.allocated += take
            u.amount -= take


# ---- aging ------------------------------------------------------------------------------------

def bucket_labels(edges: list[int]) -> list[str]:
    labels = ["Current"]
    lo = 1
    for e in edges:
        labels.append(f"{lo}-{e}")
        lo = e + 1
    labels.append(f"{edges[-1]}+")
    return labels


def parse_edges(text: str) -> list[int]:
    try:
        edges = [int(x) for x in text.split(",") if x.strip()]
    except ValueError:
        raise InputError("--buckets must be whole numbers like 30,60,90") from None
    if not edges or any(e < 1 for e in edges) or edges != sorted(set(edges)):
        raise InputError("--buckets must be increasing positive whole numbers like 30,60,90")
    return edges


def bucket_of(days: int, edges: list[int]) -> int:
    if days <= 0:
        return 0
    for i, e in enumerate(edges, 1):
        if days <= e:
            return i
    return len(edges) + 1


@dataclass
class Item:
    inv: Invoice
    days: int
    bucket: int


def age(ledger: Ledger, as_of: dt.date, edges: list[int], by: str = "due", include_zero: bool = False) -> list[Item]:
    items = []
    for inv in ledger.invoices:
        if inv.issue > as_of:
            continue
        if inv.open == 0 and not include_zero:
            continue
        days = (as_of - (inv.due if by == "due" else inv.issue)).days
        items.append(Item(inv, days, bucket_of(days, edges)))
    items.sort(key=lambda i: (i.inv.currency, i.inv.customer.lower(), i.inv.due, i.inv.invoice))
    return items


def summarize(items: list[Item], nbuckets: int) -> dict[tuple[str, str], list[Decimal]]:
    """(currency, customer) -> amounts per bucket."""
    out: dict[tuple[str, str], list[Decimal]] = defaultdict(lambda: [Decimal(0)] * nbuckets)
    for it in items:
        row = out[(it.inv.currency, it.inv.customer)]
        row[it.bucket] = row[it.bucket] + it.inv.open
    return dict(sorted(out.items(), key=lambda kv: (kv[0][0], kv[0][1].lower())))

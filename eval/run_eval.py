"""Check ar-aging against two independent engines.

  python eval/run_eval.py workbooks --seed 1 --n 200     LibreOffice recalculates the workbook; compare every cell
  python eval/run_eval.py sql --seed 1 --n 2000           SQLite (julianday + CASE) recomputes the buckets from the raw rows
  python eval/run_eval.py dialects --seed 1 --n 300       the same ledger in three CSV dialects must give the same report
  python eval/run_eval.py allocation --seed 1 --n 2000    SQLite window functions recompute oldest-first allocation of unapplied cash

Nothing is labelled by hand. Only counts are printed.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import random
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from ar_aging.core import age, allocate_oldest, load  # noqa: E402
from ar_aging.report import groups, labels, serial, to_csv, table, workbook  # noqa: E402
from ar_aging.xlsxw import write_xlsx  # noqa: E402

CSV_FILTER = "csv:Text - txt - csv (StarCalc):44,34,76,1,,0,false,false,false,false,false,-1"
NAMES = ["Acme GmbH", "ACME GMBH", "Borealis Ltd", "Dune & Co", "O'Neil", "Zeta *", "Ünal Ticaret", "Stern?", "a~b", "Нурлан ТОО", "Lima Ltda", "  padded  "]


def gen(rnd: random.Random):
    as_of = dt.date(2027, 1, 1) + dt.timedelta(days=rnd.randint(0, 800))
    edges = rnd.choice([[30, 60, 90], [30, 60, 90], [15, 45], [7, 14, 30, 60, 120], [1, 2, 3]])
    by = rnd.choice(["due", "due", "issue"])
    ccys = rnd.choice([[""], ["EUR"], ["EUR", "USD"], ["EUR", "USD", "KZT"]])
    invs, pays = [], []
    names = rnd.sample(NAMES, rnd.randint(1, 7))
    for i in range(rnd.randint(1, 40)):
        issue = as_of + dt.timedelta(days=rnd.randint(-400, 20))
        due = issue + dt.timedelta(days=rnd.choice([0, 7, 14, 30, 45, 60]))
        amount = Decimal(rnd.randint(-50000, 5000000)) / 100
        if amount == 0:
            amount = Decimal("10.00")
        invs.append([f"INV-{i + 1:04d}", rnd.choice(names).strip(), issue, due, amount, rnd.choice(ccys)])
        for _ in range(rnd.choice([0, 0, 1, 1, 2])):
            when = issue + dt.timedelta(days=rnd.randint(0, 200))
            part = (amount * Decimal(rnd.choice([1, 1, 50, 25, 125])) / 100).quantize(Decimal("0.01"))
            pays.append([f"INV-{i + 1:04d}", when, part])
    return as_of, edges, by, invs, pays


def csv_text(invs, pays, dialect: str):
    def d(x):
        return x.strftime("%d.%m.%Y") if dialect == "eu" else x.isoformat()

    def m(x):
        s = f"{x:.2f}"
        return s.replace(".", ",") if dialect == "eu" else s

    delim = {"iso": ",", "eu": ";", "tab": "\t"}[dialect]
    hdr = {"iso": ["invoice", "customer", "issue_date", "due_date", "amount", "currency"], "eu": ["Number", "Client", "Date", "Due", "Total", "CCY"], "tab": ["doc", "debtor", "issued", "maturity", "gross", "currency"]}[dialect]
    b = io.StringIO()
    w = csv.writer(b, delimiter=delim, lineterminator="\n")
    w.writerow(hdr)
    for r in invs:
        w.writerow([r[0], r[1], d(r[2]), d(r[3]), m(r[4]), r[5]])
    p = io.StringIO()
    w = csv.writer(p, delimiter=delim, lineterminator="\n")
    w.writerow({"iso": ["invoice", "date", "amount"], "eu": ["Number", "Received", "Received amount"], "tab": ["doc", "date", "paid"]}[dialect])
    for r in pays:
        w.writerow([r[0], d(r[1]), m(r[2])])
    return b.getvalue(), p.getvalue()


def ledger_from(invs, pays, as_of, dialect="iso"):
    a, b = csv_text(invs, pays, dialect)
    kw = {"date_format": "%d.%m.%Y", "decimal_comma": True} if dialect == "eu" else {}
    if dialect == "eu":
        return load(a, b, as_of, mapping={"payments.amount": "Received amount", "payments.date": "Received"}, **kw)
    return load(a, b, as_of)


def lo_convert(files, outdir):
    subprocess.run(["soffice", "--headless", "--convert-to", CSV_FILTER, "--outdir", str(outdir)] + [str(f) for f in files], check=True, capture_output=True, timeout=1800)


def close(a, b):
    return abs(a - b) <= 1e-6


def cmd_workbooks(a) -> int:
    rnd = random.Random(a.seed)
    work = Path(tempfile.mkdtemp(prefix="araging-"))
    cases = []
    try:
        for i in range(a.n):
            as_of, edges, by, invs, pays = gen(rnd)
            led = ledger_from(invs, pays, as_of)
            items = age(led, as_of, edges, by, include_zero=True)
            write_xlsx(work / f"w{i}.xlsx", workbook(items, edges, as_of, by, cached=False))
            cases.append((items, edges, as_of, by))
        files = sorted(work.glob("w*.xlsx"), key=lambda p: int(p.stem[1:]))
        for k in range(0, len(files), 100):
            lo_convert(files[k:k + 100], work)
        cells = bad = bad_wb = 0
        examples = []
        for i, (items, edges, as_of, by) in enumerate(cases):
            ok = True
            det = list(csv.reader(open(work / f"w{i}-Detail.csv", encoding="utf-8")))[1:]
            labs = labels(edges)
            if len(det) != len(items):
                ok = False
            else:
                for it, row in zip(items, det):
                    for exp, got in ((float(it.inv.open), row[7]), (float(it.days), row[8]), (labs[it.bucket], row[9])):
                        cells += 1
                        good = (got == exp) if isinstance(exp, str) else _num_eq(got, exp)
                        if not good:
                            ok = False
                            bad += 1
                            if len(examples) < a.show:
                                examples.append(("detail", i, exp, got))
            summ = list(csv.reader(open(work / f"w{i}-Summary.csv", encoding="utf-8")))
            gs = groups(items, len(labs))
            for r, (c, name, amts) in enumerate(gs):
                row = summ[3 + r]
                exp = [float(x) for x in amts] + [float(sum(amts, Decimal(0))), float(sum(amts, Decimal(0)) - amts[0])]
                for e, g in zip(exp, row[2:2 + len(exp)]):
                    cells += 1
                    if not _num_eq(g, e):
                        ok = False
                        bad += 1
                        if len(examples) < a.show:
                            examples.append(("summary", i, e, g))
            bad_wb += (not ok)
    finally:
        if not a.keep:
            shutil.rmtree(work, ignore_errors=True)
    print(f"workbooks: {a.n} (seed {a.seed}); cells compared: {cells}")
    print(f"workbooks with any cell different: {bad_wb}   cells different: {bad}")
    for e in examples:
        print("  e.g.", e)
    return 0 if not bad_wb else 1


def _num_eq(got: str, exp: float) -> bool:
    try:
        return close(float(got), exp)
    except ValueError:
        return False


def cmd_sql(a) -> int:
    rnd = random.Random(a.seed)
    bad = total = 0
    examples = []
    for i in range(a.n):
        as_of, edges, by, invs, pays = gen(rnd)
        led = ledger_from(invs, pays, as_of)
        items = age(led, as_of, edges, by, include_zero=True)
        labs = labels(edges)
        db = sqlite3.connect(":memory:")
        db.execute("create table inv(id text, cust text, ccy text, issue text, due text, cents integer)")
        db.execute("create table pay(id text, day text, cents integer)")
        db.executemany("insert into inv values (?,?,?,?,?,?)", [(r[0], r[1].strip(), r[5], r[2].isoformat(), r[3].isoformat(), int(r[4] * 100)) for r in invs])
        db.executemany("insert into pay values (?,?,?)", [(r[0], r[1].isoformat(), int(r[2] * 100)) for r in pays])
        ref = "due" if by == "due" else "issue"
        whens = " ".join(f"when days <= {e} then {k}" for k, e in enumerate(edges, 1))
        q = f"""
        select cust, ccy, case when days <= 0 then 0 {whens} else {len(edges) + 1} end as b, sum(open_c)
        from (select i.cust, i.ccy, i.cents - coalesce((select sum(p.cents) from pay p where p.id = i.id and p.day <= :asof), 0) as open_c,
                     cast(julianday(:asof) - julianday(i.{ref}) as integer) as days
              from inv i where i.issue <= :asof)
        where open_c <> 0 group by 1, 2, 3"""
        sql = {(c, name): {} for c, name, _ in groups(items, len(labs))}
        rows = db.execute(q, {"asof": as_of.isoformat()}).fetchall()
        exp = {}
        for name, ccy, b, cents in rows:
            d = exp.setdefault((ccy, name.casefold()), {})
            d[b] = d.get(b, 0) + cents
        mine = {}
        for c, name, amts in groups([it for it in items if it.inv.open != 0], len(labs)):
            mine.setdefault((c, name.casefold()), {})
            for k, v in enumerate(amts):
                mine[(c, name.casefold())][k] = mine[(c, name.casefold())].get(k, 0) + int(v * 100)
        exp = {k: {b: v for b, v in d.items() if v != 0} for k, d in exp.items()}
        mine = {k: {b: v for b, v in d.items() if v != 0} for k, d in mine.items()}
        exp = {k: d for k, d in exp.items() if d}
        mine = {k: d for k, d in mine.items() if d}
        total += 1
        if exp != mine:
            bad += 1
            if len(examples) < a.show:
                examples.append((i, sorted(set(exp) ^ set(mine))[:3], [(k, exp.get(k), mine.get(k)) for k in list(exp)[:2]]))
    print(f"ledgers: {total} (seed {a.seed}); ledgers where the bucket totals differ from SQLite: {bad}")
    for e in examples:
        print("  e.g.", e)
    return 0 if not bad else 1


def cmd_dialects(a) -> int:
    rnd = random.Random(a.seed)
    bad = 0
    for i in range(a.n):
        as_of, edges, by, invs, pays = gen(rnd)
        outs = []
        for d in ("iso", "eu", "tab"):
            led = ledger_from(invs, pays, as_of, d)
            items = age(led, as_of, edges, by, include_zero=True)
            h, rows = table(items, edges)
            outs.append(to_csv(h, rows))
        if len(set(outs)) != 1:
            bad += 1
    print(f"ledgers: {a.n} (seed {a.seed}); ledgers where the three dialects give different reports: {bad}")
    return 0 if not bad else 1


def cmd_allocation(a) -> int:
    rnd = random.Random(a.seed)
    bad = total = allocated_any = 0
    for i in range(a.n):
        as_of, edges, by, invs, pays = gen(rnd)
        unapplied = []
        for _ in range(rnd.randint(0, 6)):
            r = rnd.choice(invs)
            when = as_of + dt.timedelta(days=rnd.randint(-120, 30))
            # case variants only for ASCII names: SQLite's lower() folds ASCII letters only
            name = rnd.choice([r[1], r[1].upper()]) if r[1].isascii() else r[1]
            unapplied.append([name, r[5], when, Decimal(rnd.randint(1, 3000000)) / 100])
        inv_text, _ = csv_text(invs, [], "iso")
        p = io.StringIO()
        w = csv.writer(p, lineterminator="\n")
        w.writerow(["invoice", "customer", "currency", "date", "amount"])
        for r in pays:
            w.writerow([r[0], "", "", r[1].isoformat(), f"{r[2]:.2f}"])
        for cust, ccy, when, amt in unapplied:
            w.writerow(["", cust, ccy, when.isoformat(), f"{amt:.2f}"])
        led = load(inv_text, p.getvalue(), as_of)
        allocate_oldest(led, as_of)
        mine_open = {inv.invoice: int(inv.open * 100) for inv in led.invoices if inv.issue <= as_of}
        fold = lambda t: "".join(ch.lower() if ch.isascii() else ch for ch in t)  # same as SQLite lower()
        mine_left = {(u.currency, fold(u.customer)): 0 for u in led.unapplied}
        for u in led.unapplied:
            mine_left[(u.currency, fold(u.customer))] += int(u.amount * 100)
        db = sqlite3.connect(":memory:")
        db.execute("create table inv(id text, cust text, ccy text, issue text, due text, cents integer)")
        db.execute("create table pay(id text, day text, cents integer)")
        db.execute("create table una(cust text, ccy text, day text, cents integer)")
        db.executemany("insert into inv values (?,?,?,?,?,?)", [(r[0], r[1].strip(), r[5], r[2].isoformat(), r[3].isoformat(), int(r[4] * 100)) for r in invs])
        db.executemany("insert into pay values (?,?,?)", [(r[0], r[1].isoformat(), int(r[2] * 100)) for r in pays])
        db.executemany("insert into una values (?,?,?,?)", [(c, ccy, d.isoformat(), int(m * 100)) for c, ccy, d, m in unapplied])
        q = """
        with o as (
          select i.id, lower(i.cust) as k, i.ccy, i.due, i.issue,
                 i.cents - coalesce((select sum(p.cents) from pay p where p.id = i.id and p.day <= :asof), 0) as open_c
          from inv i where i.issue <= :asof),
        pool as (select lower(cust) as k, ccy, sum(cents) as u from una where day <= :asof group by 1, 2),
        pos as (select o.*, coalesce(sum(open_c) over (partition by k, ccy order by due, issue, id
                       rows between unbounded preceding and 1 preceding), 0) as before
                from o where open_c > 0)
        select o.id, o.open_c - coalesce((select max(0, min(pos.open_c, pool.u - pos.before)) from pos join pool
                                         on pool.k = pos.k and pool.ccy = pos.ccy where pos.id = o.id), 0)
        from o"""
        exp_open = dict(db.execute(q, {"asof": as_of.isoformat()}).fetchall())
        q2 = """select p.k, p.ccy, max(0, p.u - coalesce((select sum(x.open_c) from (
                  select lower(i.cust) as k, i.ccy, i.cents - coalesce((select sum(pp.cents) from pay pp where pp.id = i.id and pp.day <= :asof), 0) as open_c
                  from inv i where i.issue <= :asof) x where x.k = p.k and x.ccy = p.ccy and x.open_c > 0), 0))
                from (select lower(cust) as k, ccy, sum(cents) as u from una where day <= :asof group by 1, 2) p"""
        exp_left = {(ccy, k): v for k, ccy, v in db.execute(q2, {"asof": as_of.isoformat()}).fetchall()}
        total += 1
        allocated_any += any(inv.allocated for inv in led.invoices)
        if exp_open != mine_open or exp_left != mine_left:
            bad += 1
            if a.show:
                print("  e.g. ledger", i, {k: (exp_open.get(k), mine_open.get(k)) for k in exp_open if exp_open.get(k) != mine_open.get(k)},
                      {k: (exp_left.get(k), mine_left.get(k)) for k in set(exp_left) | set(mine_left) if exp_left.get(k) != mine_left.get(k)})
                a.show -= 1
    print(f"ledgers: {total} (seed {a.seed}), {allocated_any} with cash allocated; ledgers where open amounts or "
          f"remaining unapplied cash differ from SQLite: {bad}")
    return 0 if not bad else 1


def main() -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, n in (("workbooks", 200), ("sql", 2000), ("dialects", 300), ("allocation", 2000)):
        s = sub.add_parser(name)
        s.add_argument("--seed", type=int, default=1)
        s.add_argument("--n", type=int, default=n)
        s.add_argument("--keep", action="store_true")
        s.add_argument("--show", type=int, default=0)
    a = p.parse_args()
    return {"workbooks": cmd_workbooks, "sql": cmd_sql, "dialects": cmd_dialects, "allocation": cmd_allocation}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path

from ar_aging.cli import main
from ar_aging.core import age, allocate_oldest, load
from ar_aging.report import detail_table, table, to_json

EX = Path(__file__).resolve().parent.parent / "examples"
ASOF = dt.date(2027, 3, 31)
INV = """invoice,customer,issue_date,due_date,amount,currency
A1,Acme,2027-01-01,2027-01-31,1000.00,EUR
A2,Acme,2027-02-01,2027-03-03,500.00,EUR
A3,Acme,2027-03-20,2027-04-19,200.00,EUR
A4,Acme,2027-04-05,2027-05-05,900.00,EUR
CN,Acme,2027-02-10,2027-02-10,-100.00,EUR
M1,Multi,2027-01-01,2027-01-31,100.00,EUR
M2,Multi,2027-01-01,2027-01-31,100.00,USD
"""


def run(capsys, *a):
    code = main([str(x) for x in a])
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def test_payment_without_invoice_becomes_unapplied_with_inferred_currency():
    led = load(INV, "invoice,customer,date,amount\n,ACME,2027-03-01,1200.00\n", ASOF)
    assert [(u.customer, u.currency, u.amount) for u in led.unapplied] == [("ACME", "EUR", Decimal("1200.00"))]
    assert led.unapplied_by_customer() == {("EUR", "acme"): Decimal("1200.00")}
    assert all(i.paid == 0 for i in led.invoices) and not led.warnings


def test_currency_column_wins_and_ambiguous_currency_is_ignored_with_warning():
    pay = "invoice,customer,currency,date,amount\n,Multi,usd,2027-03-01,40\n,Multi,,2027-03-01,50\n"
    led = load(INV, pay, ASOF)
    assert [(u.currency, u.amount) for u in led.unapplied] == [("USD", Decimal("40"))]
    assert any("EUR, USD" in w and "ignored" in w for w in led.warnings)


def test_unknown_invoice_with_customer_is_kept_and_without_customer_is_dropped():
    pay = "invoice,customer,date,amount\nZZ-9,Acme,2027-03-01,10\nZZ-8,,2027-03-01,20\n,,2027-03-01,30\n"
    led = load(INV, pay, ASOF)
    assert [u.amount for u in led.unapplied] == [Decimal("10")]
    assert sum("ignored" in w for w in led.warnings) == 2 and any("kept as unapplied" in w for w in led.warnings)


def test_payments_after_as_of_are_skipped_for_both_kinds():
    led = load(INV, "invoice,customer,date,amount\nA1,,2027-04-02,1000\n,Acme,2027-04-02,500\n", ASOF)
    assert led.unapplied == [] and next(i for i in led.invoices if i.invoice == "A1").paid == 0


def test_allocate_oldest_due_first_skips_credit_notes_and_future_invoices():
    led = load(INV, "invoice,customer,date,amount\n,Acme,2027-03-01,1300\n,Acme,2027-03-15,1000\n", ASOF)
    allocate_oldest(led, ASOF)
    inv = {i.invoice: i for i in led.invoices}
    assert inv["A1"].allocated == Decimal("1000.00") and inv["A1"].open == 0
    assert inv["A2"].allocated == Decimal("500.00") and inv["A3"].allocated == Decimal("200.00")
    assert inv["A4"].allocated == 0  # issued after the as-of date
    assert inv["CN"].allocated == 0 and inv["CN"].open == Decimal("-100.00")
    assert led.unapplied_by_customer() == {("EUR", "acme"): Decimal("600")}


def test_allocation_respects_existing_payments_and_currency():
    pay = "invoice,customer,currency,date,amount\nA1,,,2027-02-01,900\n,Acme,EUR,2027-03-01,150\n,Multi,USD,2027-03-01,100\n"
    led = load(INV, pay, ASOF)
    allocate_oldest(led, ASOF)
    inv = {i.invoice: i for i in led.invoices}
    assert inv["A1"].open == 0 and inv["A1"].allocated == 100 and inv["A2"].allocated == 50
    assert inv["M2"].open == 0 and inv["M1"].open == 100


def test_table_adds_unapplied_and_net_only_when_needed():
    led = load(INV, "invoice,customer,date,amount\n,Acme,2027-03-01,300\n", ASOF)
    items = age(led, ASOF, [30, 60, 90])
    h, rows = table(items, [30, 60, 90], led)
    assert h[-2:] == ["unapplied", "net"]
    acme = next(r for r in rows if r[0] == "Acme")
    assert acme[-2:] == ["-300.00", "1300.00"]
    h0, _ = table(age(load(INV, None, ASOF), ASOF, [30, 60, 90]), [30, 60, 90], load(INV, None, ASOF))
    assert "unapplied" not in h0


def test_customer_with_only_unapplied_cash_gets_a_row():
    led = load(INV, "invoice,customer,currency,date,amount\n,Newco,EUR,2027-03-01,75\n", ASOF)
    _, rows = table(age(led, ASOF, [30]), [30], led)
    assert next(r for r in rows if r[0] == "Newco")[-2:] == ["-75.00", "-75.00"]


def test_detail_shows_allocated_column_after_allocation():
    led = load(INV, "invoice,customer,date,amount\n,Acme,2027-03-01,1100\n", ASOF)
    allocate_oldest(led, ASOF)
    h, rows = detail_table(age(led, ASOF, [30, 60]), [30, 60])
    assert "allocated" in h
    a2 = next(r for r in rows if "A2" in r)
    assert a2[h.index("allocated")] == "100.00"


def test_json_has_unapplied_and_net():
    led = load(INV, "invoice,customer,date,amount\n,Acme,2027-03-01,300\n", ASOF)
    data = json.loads(to_json(age(led, ASOF, [30]), [30], ASOF, "due", led.warnings, led))
    assert data["unapplied_payments"][0]["unapplied"] == "300.00"
    acme = next(c for c in data["customers"] if c["customer"] == "Acme")
    assert acme["unapplied"] == "-300.00" and acme["net"] == "1300.00"


def test_cli_examples_match_committed_output(capsys):
    base = [EX / "invoices.csv", "--payments", EX / "payments_unapplied.csv", "--as-of", "2027-03-31"]
    assert run(capsys, *base)[1] == (EX / "summary_unapplied.md").read_text()
    assert run(capsys, *base, "--allocate", "oldest")[1] == (EX / "summary_allocated.md").read_text()


def test_net_without_allocation_equals_total_after_full_allocation(capsys):
    base = [EX / "invoices.csv", "--payments", EX / "payments_unapplied.csv", "--as-of", "2027-03-31", "--format", "json"]
    plain = json.loads(run(capsys, *base)[1])
    alloc = json.loads(run(capsys, *base, "--allocate", "oldest")[1])
    def by_ccy(rows, key):
        out = {}
        for r in rows:
            out[r["currency"]] = out.get(r["currency"], Decimal(0)) + Decimal(r.get(key, r["total"]))
        return out
    assert by_ccy(plain["customers"], "net") == by_ccy(alloc["customers"], "total") == {"EUR": Decimal("1750.74"), "USD": Decimal("-150.00")}


def test_cli_reminders_warn_about_unapplied_cash(capsys, tmp_path):
    base = [EX / "invoices.csv", "--payments", EX / "payments_unapplied.csv", "--as-of", "2027-03-31", "--reminders", tmp_path / "r"]
    code, _, err = run(capsys, *base)
    assert code == 0 and "Borealis Ltd has 2000.00 EUR of unapplied payments" in err
    code, _, err = run(capsys, *base[:-2], "--allocate", "oldest", "--reminders", tmp_path / "r2")
    assert "Borealis" not in err

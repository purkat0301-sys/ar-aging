import datetime as dt
from decimal import Decimal

import pytest

from ar_aging.core import InputError, age, bucket_labels, bucket_of, load, parse_amount, parse_date, parse_edges, summarize
from conftest import ASOF, INV, PAY


def test_open_amounts_ignore_payments_after_the_as_of_date(ledger):
    by = {i.invoice: i for i in ledger.invoices}
    assert by["A1"].open == Decimal("600.00")
    assert by["B1"].open == 0
    assert by["A2"].open == Decimal("500.00")  # paid on 2027-04-10, after the report date


def test_time_travel():
    later = load(INV, PAY, dt.date(2027, 4, 30))
    assert {i.invoice: i.open for i in later.invoices}["A2"] == 0


def test_age_buckets_by_due_date(ledger):
    items = {i.inv.invoice: i for i in age(ledger, ASOF, [30, 60, 90])}
    assert "B1" not in items  # nothing open
    assert (items["A1"].days, items["A1"].bucket) == (59, 2)
    assert (items["A2"].days, items["A2"].bucket) == (28, 1)
    assert (items["C1"].days, items["C1"].bucket) == (-30, 0)


def test_age_by_issue_date(ledger):
    items = {i.inv.invoice: i for i in age(ledger, ASOF, [30, 60, 90], by="issue")}
    assert items["A1"].days == 89 and items["A1"].bucket == 3


@pytest.mark.parametrize("days,expected", [(-5, 0), (0, 0), (1, 1), (30, 1), (31, 2), (90, 3), (91, 4), (4000, 4)])
def test_bucket_boundaries(days, expected):
    assert bucket_of(days, [30, 60, 90]) == expected


def test_invoices_issued_after_the_report_date_are_left_out():
    led = load(INV, PAY, dt.date(2027, 1, 15))
    assert {i.inv.invoice for i in age(led, dt.date(2027, 1, 15), [30])} == {"A1", "B1"}


def test_include_zero(ledger):
    assert "B1" in {i.inv.invoice for i in age(ledger, ASOF, [30], include_zero=True)}


def test_credit_notes_and_overpayments_reduce_the_bucket():
    inv = "invoice,customer,due_date,amount\nX1,Z,2027-01-01,100\nX2,Z,2027-01-01,-30\nX3,Z,2027-01-01,50\n"
    led = load(inv, "invoice,amount\nX3,80\n", dt.date(2027, 3, 1))
    row = list(summarize(age(led, dt.date(2027, 3, 1), [30, 60]), 4).values())[0]
    assert row[2] == Decimal("100") - 30 + 50 - 80


def test_currencies_stay_apart(ledger):
    rows = summarize(age(ledger, ASOF, [30, 60, 90]), 5)
    assert {k[0] for k in rows} == {"EUR", "USD"}


def test_bucket_labels_and_edges():
    assert bucket_labels([30, 60, 90]) == ["Current", "1-30", "31-60", "61-90", "90+"]
    assert parse_edges("15, 45") == [15, 45]
    for bad in ("", "30,30", "60,30", "0,30", "a,b"):
        with pytest.raises(InputError):
            parse_edges(bad)


def test_aliases_and_mapping():
    text = "Number;Client;Due;Total\nI1;K;31.01.2027;1.234,50\n"
    led = load(text, date_format="%d.%m.%Y", decimal_comma=True)
    assert led.invoices[0].amount == Decimal("1234.50") and led.invoices[0].due == dt.date(2027, 1, 31)
    led = load("ref,who,due,sum\nI1,K,2027-01-31,5\n", mapping={"invoice": "ref", "customer": "who", "amount": "sum"})
    assert led.invoices[0].invoice == "I1"


@pytest.mark.parametrize(
    "text,msg",
    [
        ("", "empty"),
        ("invoice,customer,amount\nI1,K,5\n", "due_date"),
        ("invoice,customer,due_date,amount\nI1,K,2027-01-01,abc\n", "not a number"),
        ("invoice,customer,due_date,amount\nI1,K,31/01/2027,5\n", "not a date"),
        ("invoice,customer,due_date,amount\nI1,K,2027-01-01,5\nI1,K,2027-01-01,6\n", "twice"),
        ("invoice,customer,due_date,amount\n,K,2027-01-01,6\n", "empty"),
    ],
)
def test_input_errors(text, msg):
    with pytest.raises(InputError, match=msg):
        load(text)


def test_warnings():
    led = load("invoice,customer,issue_date,due_date,amount\nI1,K,2027-02-01,2027-01-01,5\n", "invoice,amount\nZZ,5\n")
    assert any("due before" in w for w in led.warnings) and any("not in the invoice file" in w for w in led.warnings)


def test_amount_and_date_parsing():
    assert parse_amount("(1,234.50)", False) == Decimal("-1234.50")
    assert parse_amount("1 234,50", True) == Decimal("1234.50")
    assert parse_amount("\u00a01.000,00", True) == Decimal("1000.00")
    assert parse_date("2027-01-31T10:00:00", None) == dt.date(2027, 1, 31)
    with pytest.raises(InputError):
        parse_date("2027-02-30", None)


def test_bom_semicolon_and_tab_delimiters():
    led = load("\ufeffinvoice;customer;due_date;amount\nI1;K;2027-01-01;5\n")
    assert led.invoices[0].customer == "K"
    led = load("invoice\tcustomer\tdue_date\tamount\nI1\tK\t2027-01-01\t5\n")
    assert led.invoices[0].amount == 5

import datetime as dt
import json
import zipfile
from pathlib import Path

import pytest

from ar_aging.cli import main
from ar_aging.core import age, load
from ar_aging.report import detail_table, groups, labels, reminders, table, to_csv, to_json, to_md, workbook
from conftest import ASOF, INV, PAY

EX = Path(__file__).resolve().parent.parent / "examples"


def test_summary_table_and_totals(ledger):
    items = age(ledger, ASOF, [30, 60, 90])
    header, rows = table(items, [30, 60, 90])
    assert header[:3] == ["customer", "currency", "Current"]
    acme = next(r for r in rows if r[0] == "Acme")
    assert acme[3:5] == ["500.00", "600.00"] or acme[2:] == ["0.00", "500.00", "600.00", "0.00", "0.00", "1100.00", "1100.00"]
    assert [r[0] for r in rows if r[0] == "TOTAL"] == ["TOTAL", "TOTAL"]  # one per currency


def test_names_that_differ_only_in_case_are_one_customer():
    led = load("invoice,customer,due_date,amount\n1,ACME,2027-01-01,5\n2,Acme,2027-01-01,7\n", None, ASOF)
    gs = groups(age(led, ASOF, [30]), 3)
    assert len(gs) == 1 and gs[0][1] == "ACME" and sum(gs[0][2]) == 12


def test_json_shape(ledger):
    data = json.loads(to_json(age(ledger, ASOF, [30, 60, 90]), [30, 60, 90], ASOF, "due", []))
    assert data["as_of"] == "2027-03-31" and data["buckets"][0] == "Current"
    assert {c["customer"] for c in data["customers"]} == {"Acme", "Cedar"}
    assert data["invoices"][0]["bucket"] in data["buckets"]


def test_workbook_has_live_formulas_and_cached_values(ledger, tmp_path):
    from ar_aging.xlsxw import Formula, write_xlsx

    items = age(ledger, ASOF, [30, 60, 90])
    sheets = workbook(items, [30, 60, 90], ASOF, "due")
    assert [s["name"] for s in sheets] == ["Summary", "Detail"]
    open_cell = sheets[1]["rows"][1][7]
    assert isinstance(open_cell.value, Formula) and open_cell.value.text == "F2-G2" and open_cell.value.cached == 600.0
    bare = workbook(items, [30, 60, 90], ASOF, "due", cached=False)
    assert bare[1]["rows"][1][7].value.cached is None
    f = tmp_path / "a.xlsx"
    write_xlsx(f, sheets)
    assert zipfile.is_zipfile(f)


def test_reminders_only_for_overdue_items(ledger):
    files = reminders(age(ledger, ASOF, [30, 60, 90]), ASOF)
    assert list(files) == ["Acme_EUR.txt"]
    assert "A1: due 2027-01-31, 59 days overdue, open 600.00" in files["Acme_EUR.txt"]
    assert "Total overdue: 1100.00 EUR" in files["Acme_EUR.txt"]


def test_reminder_file_names_are_safe():
    led = load("invoice,customer,due_date,amount\n1,../../etc/passwd,2027-01-01,5\n", None, ASOF)
    (name,) = reminders(age(led, ASOF, [30]), ASOF)
    assert name == "etc_passwd.txt"


def run(capsys, *a):
    code = main([str(x) for x in a])
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def test_cli_markdown(capsys):
    code, out, err = run(capsys, EX / "invoices.csv", "--payments", EX / "payments.csv", "--as-of", "2027-03-31")
    assert code == 0 and "| Borealis Ltd | EUR |" in out and "TOTAL" in out


def test_cli_detail_csv(capsys):
    code, out, _ = run(capsys, EX / "invoices.csv", "--payments", EX / "payments.csv", "--as-of", "2027-03-31", "--detail", "--format", "csv")
    lines = out.strip().splitlines()
    assert lines[0].startswith("invoice,customer") and any(l.startswith("INV-001,") for l in lines)


def test_cli_xlsx_and_reminders(tmp_path, capsys):
    f = tmp_path / "a.xlsx"
    code, _, err = run(capsys, EX / "invoices.csv", "--payments", EX / "payments.csv", "--as-of", "2027-03-31", "--format", "xlsx", "--out", f, "--reminders", tmp_path / "r")
    assert code == 0 and zipfile.is_zipfile(f) and "reminder draft" in err
    assert (tmp_path / "r" / "Acme_GmbH_EUR.txt").exists()
    assert not any("Dune" in p.name for p in (tmp_path / "r").iterdir())  # only a credit note, nothing to chase


def test_cli_xlsx_needs_out(capsys):
    assert run(capsys, EX / "invoices.csv", "--as-of", "2027-03-31", "--format", "xlsx")[0] == 2


@pytest.mark.parametrize(
    "extra",
    [["--buckets", "60,30"], ["--as-of", "31-03-2027"], ["--map", "nonsense"], ["--map", "customer=Nope"], ["--reminders", "x", "--by", "issue"]],
)
def test_cli_errors_exit_2(extra, capsys, tmp_path):
    args = [EX / "invoices.csv"] + (extra if "--as-of" in extra else ["--as-of", "2027-03-31"] + extra)
    code, _, err = run(capsys, *args)
    assert code == 2 and err.startswith("ar-aging:")


def test_cli_missing_file(capsys, tmp_path):
    code, _, err = run(capsys, tmp_path / "nope.csv", "--as-of", "2027-03-31")
    assert code == 2 and "ar-aging" in err


def test_cli_custom_template(tmp_path, capsys):
    t = tmp_path / "t.txt"
    t.write_text("Hi {customer}: {total} {currency} on {as_of}\n{lines}")
    run(capsys, EX / "invoices.csv", "--payments", EX / "payments.csv", "--as-of", "2027-03-31", "--reminders", tmp_path / "r", "--template", t)
    body = (tmp_path / "r" / "Acme_GmbH_EUR.txt").read_text()
    assert body.startswith("Hi Acme GmbH:") and "2027-03-31" in body

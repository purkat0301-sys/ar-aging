import datetime as dt

import pytest

from ar_aging.core import load

INV = """invoice,customer,issue_date,due_date,amount,currency
A1,Acme,2027-01-01,2027-01-31,1000.00,EUR
A2,Acme,2027-02-01,2027-03-03,500.00,EUR
B1,Borealis,2027-01-10,2027-02-09,300.00,EUR
C1,Cedar,2027-03-01,2027-04-30,70.00,USD
"""
PAY = """invoice,date,amount
A1,2027-02-15,400.00
B1,2027-03-20,300.00
A2,2027-04-10,500.00
"""
ASOF = dt.date(2027, 3, 31)


@pytest.fixture
def ledger():
    return load(INV, PAY, ASOF)

"""Tables work on any SQL database; tests use in-memory SQLite (fast, no network, no Neon)."""

from datetime import date
from decimal import Decimal

from sqlalchemy import create_engine, select

from app.db import normalize_url, session_scope
from app.models import Account, Base, Bill, BillLine, Customer


def make_engine():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return engine


def test_bill_with_lines_round_trip():
    engine = make_engine()
    with session_scope(engine) as s:
        cust = Customer(id="CUS-1", company="comcastcares", display_name="Test User",
                        tenure_months=24)
        acc = Account(id="ACC-1", customer=cust, service_type="internet",
                      plan_name="Performance 100", monthly_price=Decimal("90.00"))
        bill = Bill(id="BIL-1", account=acc, period_start=date(2026, 10, 1),
                    period_end=date(2026, 10, 31), due_date=date(2026, 11, 15),
                    total=Decimal("150.00"))
        bill.lines = [
            BillLine(description="Performance 100", category="plan", amount=Decimal("90.00")),
            BillLine(description="Technician visit", category="fee", amount=Decimal("60.00")),
        ]
        s.add(cust)

    with session_scope(engine) as s:
        bill = s.scalars(select(Bill).where(Bill.id == "BIL-1")).one()
        assert sum(line.amount for line in bill.lines) == bill.total
        assert bill.account.customer.company == "comcastcares"


def test_money_is_exact_decimal_not_float():
    engine = make_engine()
    with session_scope(engine) as s:
        s.add(Customer(id="CUS-2", company="x", display_name="y", tenure_months=1))
        s.add(Account(id="ACC-2", customer_id="CUS-2", service_type="wireless",
                      plan_name="p", monthly_price=Decimal("0.10")))
    with session_scope(engine) as s:
        acc = s.get(Account, "ACC-2")
        assert acc.monthly_price * 3 == Decimal("0.30")  # with float this would be 0.30000000000000004


def test_rollback_on_error_keeps_database_clean():
    engine = make_engine()
    try:
        with session_scope(engine) as s:
            s.add(Customer(id="CUS-3", company="x", display_name="y", tenure_months=1))
            raise RuntimeError("something failed mid-way")
    except RuntimeError:
        pass
    with session_scope(engine) as s:
        assert s.get(Customer, "CUS-3") is None


def test_neon_url_is_converted_for_psycopg():
    assert normalize_url("postgresql://u:p@h/db?sslmode=require").startswith("postgresql+psycopg://")
    assert normalize_url("postgres://u:p@h/db").startswith("postgresql+psycopg://")

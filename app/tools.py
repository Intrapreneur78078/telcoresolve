"""Read-only tools the agent uses to look at the billing system.

Each tool:
  - has a clear name and a one-line description (the LLM sees these),
  - takes simple inputs and returns a Pydantic model (structured, validated, JSON-ready),
  - never returns personal data the LLM does not need (no customer names),
  - returns None / empty results instead of crashing when something is not found.
"""

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Account, ComplaintLink, Outage, Payment


class AccountView(BaseModel):
    account_id: str
    company: str
    service_type: str
    plan_name: str
    monthly_price: Decimal
    status: str
    tenure_months: int


class LineView(BaseModel):
    description: str
    category: str
    amount: Decimal
    authorized: bool


class BillView(BaseModel):
    bill_id: str
    period: str          # "2026-10-01 to 2026-10-31"
    due_date: str
    total: Decimal
    lines: list[LineView]


class OutageView(BaseModel):
    started_at: datetime
    ended_at: datetime
    hours: float
    note: str


class PaymentView(BaseModel):
    bill_id: str
    paid_on: str
    amount: Decimal
    days_after_due: int  # negative = paid early


def find_account(session: Session, complaint_id: str) -> AccountView | None:
    """Find the customer's account linked to this complaint (CRM lookup). None if not linked."""
    link = session.get(ComplaintLink, complaint_id)
    if link is None:
        return None
    acc = session.get(Account, link.account_id)
    return AccountView(account_id=acc.id, company=acc.customer.company,
                       service_type=acc.service_type, plan_name=acc.plan_name,
                       monthly_price=acc.monthly_price, status=acc.status,
                       tenure_months=acc.customer.tenure_months)


def get_bills(session: Session, account_id: str, last_n: int = 2) -> list[BillView]:
    """Return the last N bills (oldest first) with every line item."""
    acc = session.get(Account, account_id)
    if acc is None:
        return []
    return [
        BillView(bill_id=b.id, period=f"{b.period_start} to {b.period_end}",
                 due_date=str(b.due_date), total=b.total,
                 lines=[LineView(description=ln.description, category=ln.category,
                                 amount=ln.amount, authorized=ln.authorized) for ln in b.lines])
        for b in acc.bills[-last_n:]
    ]


def get_outages(session: Session, account_id: str) -> list[OutageView]:
    """Return recorded service outages for the account."""
    rows = session.scalars(select(Outage).where(Outage.account_id == account_id)
                           .order_by(Outage.started_at))
    return [OutageView(started_at=o.started_at, ended_at=o.ended_at,
                       hours=round((o.ended_at - o.started_at).total_seconds() / 3600, 1),
                       note=o.note) for o in rows]


def get_payments(session: Session, account_id: str) -> list[PaymentView]:
    """Return payments with how many days after the due date each was made."""
    acc = session.get(Account, account_id)
    if acc is None:
        return []
    due = {b.id: b.due_date for b in acc.bills}
    rows = session.scalars(select(Payment).where(Payment.account_id == account_id))
    return [PaymentView(bill_id=p.bill_id, paid_on=str(p.paid_on), amount=p.amount,
                        days_after_due=(p.paid_on - due[p.bill_id]).days) for p in rows]


# Registry: name -> (function, description). The agent's planner chooses from this list.
TOOLS = {
    "get_bills": (get_bills, "Last 2 bills with every line item, amount and whether the "
                             "customer authorized it. Use for any charge or amount question."),
    "get_outages": (get_outages, "Recorded service outages with duration in hours. "
                                 "Use when the customer mentions service being down."),
    "get_payments": (get_payments, "Payments and how late each was. Use for late fee "
                                   "or payment complaints."),
}

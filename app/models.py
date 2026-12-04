"""Tables for the (mocked) telecom billing system that the agent's tools read.

Mocked data, real structure: these are the records a real billing system keeps.
"""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import ForeignKey, Numeric, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

Money = Numeric(10, 2)  # exact decimal money, never float


class Base(DeclarativeBase):
    pass


class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)          # e.g. CUS-0001
    company: Mapped[str] = mapped_column(String(40))                       # e.g. comcastcares
    display_name: Mapped[str] = mapped_column(String(80))                  # fake name
    tenure_months: Mapped[int]
    accounts: Mapped[list["Account"]] = relationship(back_populates="customer")


class Account(Base):
    __tablename__ = "accounts"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)          # e.g. ACC-0001
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"))
    service_type: Mapped[str] = mapped_column(String(20))   # wireless | internet | cable_tv | home_phone
    plan_name: Mapped[str] = mapped_column(String(80))
    monthly_price: Mapped[Decimal] = mapped_column(Money)
    status: Mapped[str] = mapped_column(String(20), default="active")
    customer: Mapped[Customer] = relationship(back_populates="accounts")
    bills: Mapped[list["Bill"]] = relationship(back_populates="account", order_by="Bill.period_start")


class ComplaintLink(Base):
    """Which account a public complaint belongs to.

    Simulates the CRM step where the social-media team matches a customer's handle to an
    account. Complaints without a link -> 'account not found' path (POL-10, POL-11).
    """
    __tablename__ = "complaint_links"
    complaint_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))


class Bill(Base):
    __tablename__ = "bills"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)          # e.g. BIL-0001
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    period_start: Mapped[date]
    period_end: Mapped[date]
    due_date: Mapped[date]
    total: Mapped[Decimal] = mapped_column(Money)
    account: Mapped[Account] = relationship(back_populates="bills")
    lines: Mapped[list["BillLine"]] = relationship(back_populates="bill")


class BillLine(Base):
    __tablename__ = "bill_lines"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    bill_id: Mapped[str] = mapped_column(ForeignKey("bills.id"))
    description: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(20))  # plan | addon | third_party | fee | tax | equipment | late_fee
    amount: Mapped[Decimal] = mapped_column(Money)
    authorized: Mapped[bool] = mapped_column(default=True)  # False = no record customer ordered it
    bill: Mapped[Bill] = relationship(back_populates="lines")


class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    bill_id: Mapped[str] = mapped_column(ForeignKey("bills.id"))
    paid_on: Mapped[date]
    amount: Mapped[Decimal] = mapped_column(Money)


class Outage(Base):
    __tablename__ = "outages"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    started_at: Mapped[datetime]
    ended_at: Mapped[datetime]
    note: Mapped[str] = mapped_column(String(120), default="")


class FeeWaiver(Base):
    """Past late-fee waivers, needed for POL-5 (one waiver per 12 months)."""
    __tablename__ = "fee_waivers"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    waived_on: Mapped[date]
    amount: Mapped[Decimal] = mapped_column(Money)


# ---------- What the agent writes (Step 12) ----------

class Resolution(Base):
    """One agent run for one complaint: its current status and final outcome."""
    __tablename__ = "resolutions"
    run_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    complaint_id: Mapped[str] = mapped_column(String(40), index=True)
    status: Mapped[str] = mapped_column(String(30))  # pending_review | completed | rejected
    issue_type: Mapped[str] = mapped_column(String(30), default="")
    action: Mapped[str] = mapped_column(String(20), default="")
    credit: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    approval: Mapped[str] = mapped_column(String(20), default="")
    policy: Mapped[str] = mapped_column(String(20), default="")
    reply: Mapped[str] = mapped_column(String(2000), default="")
    reviewer: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=datetime.utcnow, onupdate=datetime.utcnow)


class AppliedCredit(Base):
    """Credits actually applied. run_id is UNIQUE: the same run can never credit twice."""
    __tablename__ = "applied_credits"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(40), unique=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    amount: Mapped[Decimal] = mapped_column(Money)
    applied_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)


class Ticket(Base):
    __tablename__ = "tickets"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(40), unique=True)
    account_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    queue: Mapped[str] = mapped_column(String(30))     # billing_team | supervisor
    summary: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)


class AuditEvent(Base):
    """Append-only log: every step of every run, for reviewers and auditors."""
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(40), index=True)
    at: Mapped[datetime] = mapped_column(default=datetime.utcnow)
    step: Mapped[str] = mapped_column(String(40))
    detail: Mapped[str] = mapped_column(String(4000))  # JSON text

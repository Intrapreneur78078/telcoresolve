"""Build the mock billing database from data/scenarios.json.

Each scenario is matched to one real complaint. Accounts get two monthly bills
(September = previous, October = current) plus any extra lines, outages, late payments
and past fee waivers the scenario describes.
"""

import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy.engine import Engine

from app.db import session_scope
from app.models import (
    Account, Base, Bill, BillLine, ComplaintLink, Customer, FeeWaiver, Outage, Payment,
)

SCENARIOS_FILE = Path("data/scenarios.json")
TODAY = date(2026, 11, 20)  # fixed reference date: same data every run
PREVIOUS = (date(2026, 9, 1), date(2026, 9, 30), date(2026, 10, 15))  # start, end, due
CURRENT = (date(2026, 10, 1), date(2026, 10, 31), date(2026, 11, 15))
FAKE_NAMES = ["Alex Morgan", "Jordan Lee", "Sam Rivera", "Taylor Brooks", "Casey Kim",
              "Riley Chen", "Jamie Patel", "Drew Garcia", "Morgan Davis", "Avery Wilson"]


def load_scenarios(path: Path = SCENARIOS_FILE) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["scenarios"]


def load_companies(sample_path: Path = Path("data/complaints_sample.jsonl")) -> dict[str, str]:
    with sample_path.open(encoding="utf-8") as f:
        return {row["id"]: row["company"] for row in map(json.loads, f)}


def _line(d: dict) -> BillLine:
    return BillLine(description=d["description"], category=d["category"],
                    amount=Decimal(d["amount"]), authorized=d.get("authorized", True))


def _bill(bill_id: str, period: tuple, plan_name: str, price: Decimal, extra: list[dict]) -> Bill:
    start, end, due = period
    lines = [BillLine(description=plan_name, category="plan", amount=price)]
    lines += [_line(e) for e in extra]
    lines.append(BillLine(description="Taxes and regulatory fees", category="tax",
                          amount=(price * Decimal("0.05")).quantize(Decimal("0.01"))))
    return Bill(id=bill_id, period_start=start, period_end=end, due_date=due,
                total=sum(line.amount for line in lines), lines=lines)


def seed(engine: Engine, reset: bool = False) -> dict[str, int]:
    if reset:
        Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)

    scenarios = load_scenarios()
    companies = load_companies()
    counts = {"accounts": 0, "bills": 0, "outages": 0, "unlinked_complaints": 0}

    with session_scope(engine) as s:
        for i, sc in enumerate(scenarios, start=1):
            acc_spec = sc.get("account")
            if acc_spec is None:  # complaint with no matching account (not billing / not found)
                counts["unlinked_complaints"] += 1
                continue

            price = Decimal(acc_spec["monthly_price"])
            prev_price = Decimal(acc_spec.get("previous_price", acc_spec["monthly_price"]))
            cust = Customer(id=f"CUS-{i:04d}", company=companies[sc["complaint_id"]],
                            display_name=FAKE_NAMES[i % len(FAKE_NAMES)],
                            tenure_months=12 + (i * 7) % 60)
            acc = Account(id=f"ACC-{i:04d}", customer=cust, service_type=acc_spec["service_type"],
                          plan_name=acc_spec["plan_name"], monthly_price=price)
            prev = _bill(f"BIL-{i:04d}-09", PREVIOUS, acc.plan_name, prev_price,
                         sc.get("previous_extra", []))
            curr = _bill(f"BIL-{i:04d}-10", CURRENT, acc.plan_name, price,
                         sc.get("current_extra", []))
            acc.bills = [prev, curr]
            s.add(cust)
            # Write customer, account and bills NOW. The rows below only refer to them by id,
            # so without this flush the database could receive them first and reject them
            # (foreign key violation: "account ACC-0001 does not exist yet").
            s.flush()
            s.add(ComplaintLink(complaint_id=sc["complaint_id"], account_id=acc.id))

            late = sc.get("previous_paid_late", False)
            paid_on = PREVIOUS[2] + timedelta(days=5 if late else -5)
            s.add(Payment(account_id=acc.id, bill_id=prev.id, paid_on=paid_on, amount=prev.total))

            for o in sc.get("outages", []):
                ended = datetime.combine(TODAY, datetime.min.time()) - timedelta(
                    days=o["ended_days_ago"]) + timedelta(hours=8)
                s.add(Outage(account_id=acc.id, started_at=ended - timedelta(hours=o["hours"]),
                             ended_at=ended, note=o.get("note", "")))
                counts["outages"] += 1

            for days in sc.get("waivers_days_ago", []):
                s.add(FeeWaiver(account_id=acc.id, waived_on=TODAY - timedelta(days=days),
                                amount=Decimal("9.99")))

            counts["accounts"] += 1
            counts["bills"] += 2
    return counts

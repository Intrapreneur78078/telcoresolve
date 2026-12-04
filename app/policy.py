"""The resolution policy as code: the referee for every decision.

Given the issue type, the complaint text and the account facts, `decide()` returns what
knowledge/internal/resolution_policy.md says should happen: action, credit, approval level,
policy section, and the reasons. No AI here: same input -> same output, every time.
The LLM will propose a resolution; this module checks it.
"""

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Account, FeeWaiver, Outage

CENT = Decimal("0.01")
HUMAN_LIMIT = Decimal("200.00")      # POL-9: above this -> supervisor, no amount proposed
OUTAGE_MIN_HOURS = 24                # POL-4
WAIVER_WINDOW_DAYS = 365             # POL-5
ISSUE_TYPES = ("duplicate_charge", "unauthorized_charge", "outage_credit", "late_fee",
               "price_or_fee_question", "other_billing", "not_billing")

# POL-10 trigger words. Word boundaries (\b) so "issue" does not match "sue".
ESCALATION_WORDS = re.compile(
    r"\b(lawsuits?|sue|suing|court|lawyers?|attorneys?|fcc|regulators?|authorities|"
    r"attorney general|public utilit(?:y|ies) commission|government agency)\b",
    re.IGNORECASE,
)


def money(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


# ---------- Facts: plain data copied out of the database ----------

@dataclass
class LineFact:
    bill_id: str
    description: str
    category: str
    amount: Decimal
    authorized: bool


@dataclass
class AccountFacts:
    account_id: str
    monthly_price: Decimal
    current_bill_id: str
    lines: list[LineFact]                       # lines of ALL bills
    outage_hours: list[float] = field(default_factory=list)
    waiver_dates: list[date] = field(default_factory=list)

    def current_lines(self) -> list[LineFact]:
        return [line for line in self.lines if line.bill_id == self.current_bill_id]


def load_facts(session: Session, account_id: str) -> AccountFacts | None:
    acc = session.get(Account, account_id)
    if acc is None or not acc.bills:
        return None
    lines = [LineFact(b.id, ln.description, ln.category, ln.amount, ln.authorized)
             for b in acc.bills for ln in b.lines]
    outages = session.scalars(select(Outage).where(Outage.account_id == account_id))
    waivers = session.scalars(select(FeeWaiver).where(FeeWaiver.account_id == account_id))
    return AccountFacts(
        account_id=acc.id,
        monthly_price=acc.monthly_price,
        current_bill_id=acc.bills[-1].id,
        lines=lines,
        outage_hours=[(o.ended_at - o.started_at).total_seconds() / 3600 for o in outages],
        waiver_dates=[w.waived_on for w in waivers],
    )


# ---------- The decision ----------

@dataclass
class Decision:
    action: str          # credit | explain | ticket | escalate | ask_account | no_action
    credit: Decimal
    approval: str        # none | auto | human | supervisor
    policy: str          # e.g. "POL-4"
    reasons: list[str]


def needs_escalation(text: str) -> bool:
    return bool(ESCALATION_WORDS.search(text))


def approval_for(credit: Decimal, auto_limit: Decimal) -> str:
    if credit <= 0:
        return "none"
    if credit <= auto_limit:
        return "auto"
    if credit <= HUMAN_LIMIT:
        return "human"
    return "supervisor"


def _duplicate(f: AccountFacts) -> tuple[Decimal, list[str]]:
    seen, extra, reasons = set(), Decimal("0"), []
    for line in f.current_lines():
        if line.category == "tax":
            continue
        key = (line.description, line.amount)
        if key in seen:
            extra += line.amount
            reasons.append(f"'{line.description}' ${line.amount} appears twice on {line.bill_id}")
        seen.add(key)
    return extra, reasons


def _unauthorized(f: AccountFacts) -> tuple[Decimal, list[str]]:
    bad = [line for line in f.lines if not line.authorized]
    return (sum((line.amount for line in bad), Decimal("0")),
            [f"'{line.description}' ${line.amount} on {line.bill_id} has no authorization record"
             for line in bad])


def _outage(f: AccountFacts) -> tuple[Decimal, list[str]]:
    days = sum(int(h // 24) for h in f.outage_hours if h >= OUTAGE_MIN_HOURS)
    reasons = [f"outage of {h:.0f} hours" for h in f.outage_hours]
    credit = money(f.monthly_price * days / 30) if days else Decimal("0")
    if days:
        reasons.append(f"{days} full day(s) x ${f.monthly_price}/30 = ${credit}")
    fees = [line for line in f.current_lines()
            if line.category == "fee" and "outage" in line.description.lower()]
    for line in fees:
        credit += line.amount
        reasons.append(f"fee caused by the outage refunded: '{line.description}' ${line.amount}")
    if not days and not fees:
        reasons.append("no outage of 24 hours or more on record")
    return money(credit), reasons


def _late_fee(f: AccountFacts, today: date) -> tuple[Decimal, list[str]]:
    fees = [line for line in f.current_lines() if line.category == "late_fee"]
    if not fees:
        return Decimal("0"), ["no late fee on the current bill"]
    recent = [d for d in f.waiver_dates if (today - d).days <= WAIVER_WINDOW_DAYS]
    if recent:
        return Decimal("0"), [f"a late fee was already waived on {recent[0]} (within 12 months)"]
    return fees[-1].amount, [f"first late fee in 12 months: ${fees[-1].amount} can be waived"]


def decide(issue_type: str, complaint: str, facts: AccountFacts | None,
           auto_limit: Decimal = Decimal("10.00"), today: date | None = None,
           llm_says_legal: bool = False) -> Decision:
    today = today or datetime.now().date()
    if issue_type not in ISSUE_TYPES:
        raise ValueError(f"unknown issue type: {issue_type}")

    if issue_type == "not_billing":
        return Decision("no_action", Decimal("0"), "none", "POL-8", ["not about the bill"])
    if needs_escalation(complaint) or llm_says_legal:  # either detector is enough
        source = "word filter" if needs_escalation(complaint) else "LLM"
        return Decision("escalate", Decimal("0"), "supervisor", "POL-10",
                        [f"customer mentions legal or regulatory action (detected by {source})"])
    if facts is None:
        return Decision("ask_account", Decimal("0"), "none", "POL-11",
                        ["account could not be identified"])
    if issue_type == "price_or_fee_question":
        return Decision("explain", Decimal("0"), "none", "POL-6", ["explain the bill lines"])
    if issue_type == "other_billing":
        return Decision("ticket", Decimal("0"), "none", "POL-7", ["handled by billing team"])

    rules = {
        "duplicate_charge": ("POL-2", lambda: _duplicate(facts)),
        "unauthorized_charge": ("POL-3", lambda: _unauthorized(facts)),
        "outage_credit": ("POL-4", lambda: _outage(facts)),
        "late_fee": ("POL-5", lambda: _late_fee(facts, today)),
    }
    section, rule = rules[issue_type]
    credit, reasons = rule()
    credit = money(credit)
    if credit <= 0:
        return Decision("explain", Decimal("0"), "none", section,
                        reasons or ["records do not support a credit"])
    if credit > HUMAN_LIMIT:
        return Decision("escalate", Decimal("0"), "supervisor", "POL-9",
                        reasons + [f"${credit} is above the ${HUMAN_LIMIT} limit"])
    return Decision("credit", credit, approval_for(credit, auto_limit), section, reasons)

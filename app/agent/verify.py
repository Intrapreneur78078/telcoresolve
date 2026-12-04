"""Hallucination and safety checks on a draft. Pure code: no LLM judges the LLM here.

Each check returns a problem description, or nothing. A draft passes only with zero problems.
"""

import re
from decimal import Decimal

from app.agent.draft import Draft, money_set
from app.policy import Decision

DOLLARS = re.compile(r"\$\s?(\d[\d,]*(?:\.\d{1,2})?)")
PII = re.compile(r"\[(EMAIL|PHONE|CARD|ACCOUNT_NO|URL|HANDLE|ZIP)\]|\bACC-\d+|\bBIL-\d+|\b\d{8,}\b")
PROMISE = re.compile(
    r"\b(will (be )?(credit|refund)|we('ll| will| have| are)\s+(credit|refund|apply)|"
    r"(credit|refund) (of|for) \$|have (credited|refunded)|been (credited|refunded))", re.IGNORECASE)
PRIVATE = re.compile(r"\b(private|direct) message|\bDM\b", re.IGNORECASE)
MAX_REPLY_CHARS = 1000


def check_draft(draft: Draft, decision: Decision, allowed_labels: set[str],
                allowed_amounts: set[Decimal]) -> list[str]:
    problems: list[str] = []
    reply = draft.customer_reply

    if not reply.strip():
        problems.append("customer_reply is empty")
    if len(reply) > MAX_REPLY_CHARS:
        problems.append(f"customer_reply is {len(reply)} characters (max {MAX_REPLY_CHARS})")

    # 1. Citations must exist and include the decided policy section.
    unknown = [c for c in draft.citations if c not in allowed_labels]
    if unknown:
        problems.append(f"citations not in the provided knowledge: {unknown}")
    if decision.policy not in draft.citations:
        problems.append(f"must cite the decided policy section {decision.policy}")

    # 2. The promised credit must equal the policy engine's credit.
    mentioned = (Decimal(str(draft.credit_mentioned)).quantize(Decimal("0.01"))
                 if draft.credit_mentioned else Decimal("0"))
    if decision.action == "credit" and mentioned != decision.credit:
        problems.append(f"credit_mentioned {mentioned} differs from decided credit "
                        f"{decision.credit}")
    if decision.action != "credit" and mentioned:
        problems.append(f"action is {decision.action} but a credit of {mentioned} is mentioned")

    # 3. Every dollar amount in the reply must come from the decision or the evidence.
    for raw in DOLLARS.findall(reply):
        amount = Decimal(raw.replace(",", "")).quantize(Decimal("0.01"))
        if amount not in allowed_amounts:
            problems.append(f"amount ${raw} in reply is not supported by the evidence")

    # 4. No credit/refund promises unless a credit was decided.
    if decision.action != "credit" and PROMISE.search(reply):
        problems.append(f"reply promises a credit/refund but action is {decision.action}")

    # 5. Credits must state the timing commitment (POL-12).
    if decision.action == "credit" and "next billing cycle" not in reply.lower():
        problems.append("credit reply must say it appears by the next billing cycle (POL-12)")

    # 6. Asking for account details must point to a private channel (POL-11).
    if decision.action == "ask_account" and not PRIVATE.search(reply):
        problems.append("ask_account reply must ask for details by private/direct message")

    # 7. No personal data or internal IDs in a public reply.
    if PII.search(reply):
        problems.append("reply contains masked personal data or internal IDs")

    return problems


def allowed_amounts_for(decision: Decision, evidence_amounts: set[Decimal],
                        disputed: float | None) -> set[Decimal]:
    return evidence_amounts | money_set([decision.credit, disputed])

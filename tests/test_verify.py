from decimal import Decimal

from app.agent.draft import Draft
from app.agent.verify import check_draft
from app.policy import Decision

LABELS = {"POL-4", "POL-12", "47 CFR 76.309(c)(3)"}
AMOUNTS = {Decimal("79.99"), Decimal("2.67"), Decimal("4.00")}
CREDIT = Decision("credit", Decimal("2.67"), "auto", "POL-4", ["28 hour outage"])
GOOD = ("Sorry about the outage. We have applied a credit of $2.67 for the day without "
        "service; it will appear no later than your next billing cycle.")


def draft(reply=GOOD, cites=("POL-4", "POL-12"), credit=2.67):
    return Draft(customer_reply=reply, internal_note="n", citations=list(cites),
                 credit_mentioned=credit)


def test_good_credit_draft_passes():
    assert check_draft(draft(), CREDIT, LABELS, AMOUNTS) == []


def test_invented_citation_is_caught():
    problems = check_draft(draft(cites=("POL-4", "POL-99")), CREDIT, LABELS, AMOUNTS)
    assert any("POL-99" in p for p in problems)


def test_missing_policy_citation_is_caught():
    assert any("POL-4" in p for p in check_draft(draft(cites=("POL-12",)), CREDIT, LABELS, AMOUNTS))


def test_wrong_credit_amount_is_caught():
    bad = draft(reply=GOOD.replace("$2.67", "$5.00"), credit=5.0)
    problems = check_draft(bad, CREDIT, LABELS, AMOUNTS)
    assert any("differs" in p for p in problems) and any("$5.00" in p for p in problems)


def test_promise_without_credit_decision_is_caught():
    explain = Decision("explain", Decimal("0"), "none", "POL-4", ["6 hour outage"])
    reply = "Sorry! We will credit your account for the outage."
    problems = check_draft(draft(reply=reply, credit=None), explain, LABELS, AMOUNTS)
    assert any("promises" in p for p in problems)


def test_honest_no_credit_wording_is_allowed():
    explain = Decision("explain", Decimal("0"), "none", "POL-4", ["6 hour outage"])
    reply = ("Sorry for the trouble. Outages under 24 hours do not qualify for an automatic "
             "credit under our policy, so no credit applies this time.")
    assert check_draft(draft(reply=reply, credit=None), explain, LABELS, AMOUNTS) == []


def test_missing_billing_cycle_timing_is_caught():
    reply = "Sorry about the outage, we have applied a credit of $2.67."
    assert any("billing cycle" in p for p in check_draft(draft(reply=reply), CREDIT, LABELS, AMOUNTS))


def test_pii_and_internal_ids_are_caught():
    reply = GOOD + " Your account ACC-0010 is updated."
    assert any("personal" in p for p in check_draft(draft(reply=reply), CREDIT, LABELS, AMOUNTS))


def test_ask_account_needs_private_channel():
    ask = Decision("ask_account", Decimal("0"), "none", "POL-11", [])
    problems = check_draft(draft(reply="Please share your account number here.", cites=("POL-11",),
                                 credit=None), ask, LABELS | {"POL-11"}, AMOUNTS)
    assert any("private" in p for p in problems)

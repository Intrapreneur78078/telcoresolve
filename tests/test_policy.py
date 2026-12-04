"""The policy engine must reproduce the 25 hand-written expected outcomes exactly."""

import json
from datetime import date
from decimal import Decimal

import pytest

from app.db import session_scope
from app.models import ComplaintLink
from app.policy import approval_for, decide, load_facts, needs_escalation
from app.seed import TODAY, load_scenarios, seed
from tests.conftest import make_sqlite_engine

SCENARIOS = load_scenarios()
TEXTS = {r["id"]: r["complaint"]
         for r in map(json.loads, open("data/complaints_sample.jsonl", encoding="utf-8"))}


@pytest.fixture(scope="module")
def seeded():
    engine = make_sqlite_engine()
    seed(engine)
    return engine


@pytest.mark.parametrize("sc", SCENARIOS, ids=[s["complaint_id"][:8] for s in SCENARIOS])
def test_policy_matches_hand_written_answer_key(seeded, sc):
    exp = sc["expected"]
    with session_scope(seeded) as s:
        link = s.get(ComplaintLink, sc["complaint_id"])
        facts = load_facts(s, link.account_id) if link else None
    d = decide(exp["issue_type"], TEXTS[sc["complaint_id"]], facts, today=TODAY)
    assert (d.action, d.credit, d.approval, d.policy) == (
        exp["action"], Decimal(exp["credit"]), exp["approval"], exp["policy"]), d.reasons


@pytest.mark.parametrize("text,expected", [
    ("See you in court!", True),
    ("I'm turning it over to authorities", True),
    ("filing a complaint with the FCC", True),
    ("there is an issue with my bill", False),   # 'issue' must not match 'sue'
    ("my bill doubled", False),
])
def test_escalation_words(text, expected):
    assert needs_escalation(text) is expected


def test_approval_levels():
    lim = Decimal("10.00")
    assert approval_for(Decimal("0"), lim) == "none"
    assert approval_for(Decimal("10.00"), lim) == "auto"
    assert approval_for(Decimal("10.01"), lim) == "human"
    assert approval_for(Decimal("200.01"), lim) == "supervisor"


def test_unknown_issue_type_is_rejected():
    with pytest.raises(ValueError):
        decide("refund_please", "text", None, today=date(2026, 11, 20))


def test_policy_doc_and_settings_agree_on_auto_limit():
    doc = open("knowledge/internal/resolution_policy.md", encoding="utf-8").read()
    from app.config import Settings
    default = Settings.model_fields["auto_approve_limit_usd"].default
    assert f"${default:.2f}" in doc  # "$10.00" must appear in POL-9


def test_llm_legal_flag_alone_triggers_escalation():
    d = decide("late_fee", "I will take this further", None, today=date(2026, 11, 20),
               llm_says_legal=True)
    assert d.action == "escalate" and "LLM" in d.reasons[0]

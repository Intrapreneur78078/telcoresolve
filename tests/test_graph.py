"""The whole agent graph with fake LLM / search (no network), real policy engine,
in-memory checkpointer and SQLite billing data. Tests every route through the graph."""

import json

from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import func, select

from app.agent.draft import Draft
from app.agent.graph import Deps, build_graph, resume_run, start_run
from app.agent.understand import Understanding
from app.db import session_scope
from app.models import AppliedCredit, AuditEvent, Resolution, Ticket
from app.rag.store import Hit, SearchResult
from app.seed import TODAY, seed
from tests.conftest import make_sqlite_engine

TEXTS = {r["id"]: r["complaint"]
         for r in map(json.loads, open("data/complaints_sample.jsonl", encoding="utf-8"))}
OUTAGE = "a4e6c8ab1196886a30a84d86c3a4d89d"   # 28h outage -> $2.67 auto
LATE = "07f7394d498503f9d76d1ce669a45d82"     # $15 late fee -> human approval


class FakeLLM:
    """Returns scripted answers; records calls like the real client."""
    def __init__(self, understanding: dict, drafts: list[dict]):
        self.understanding, self.drafts = understanding, drafts
        self.tokens_used, self.calls = 0, []

    def structured(self, system, user, schema, step, max_tokens=1500):
        self.tokens_used += 100
        self.calls.append({"step": step, "model": "fake", "tokens": 100, "seconds": 0})
        if schema is Understanding:
            return Understanding(**self.understanding)
        return Draft(**self.drafts.pop(0))


class FakeRetriever:
    def search(self, query, mode="hybrid+rerank", exclude_doc=None):
        return SearchResult([Hit("r#0", "Reg", "u", "47 CFR 76.309(c)(3)", "Credits ...", 0.9)],
                            mode)


def fake_label(label):
    return [Hit(f"{label}#0", "Policy", "p", label, f"{label} text", 1.0)]


def make(understanding, drafts):
    engine = make_sqlite_engine()
    seed(engine)
    shared = FakeLLM(understanding, drafts)
    deps = Deps(engine=engine, make_llm=lambda budget: shared, retriever=FakeRetriever(),
                fetch_label=fake_label)
    return build_graph(deps, checkpointer=InMemorySaver()), engine


def u(issue, amount=None, legal=False):
    return {"issue_type": issue, "summary": "s", "search_query": "q", "disputed_amount": amount,
            "mentions_legal_action": legal, "sentiment": "frustrated"}


def good(amount, policy):
    return {"customer_reply": f"Sorry! A credit of ${amount} will appear no later than your "
                              f"next billing cycle.", "internal_note": "n",
            "citations": [policy, "POL-12"], "credit_mentioned": float(amount)}


def count(engine, model, run_id):
    with session_scope(engine) as s:
        return s.scalar(select(func.count()).select_from(model).where(model.run_id == run_id))


def test_small_credit_runs_automatically():
    graph, engine = make(u("outage_credit"), [good("2.67", "POL-4")])
    run_id, st = start_run(graph, engine, OUTAGE, TEXTS[OUTAGE], today=str(TODAY))
    assert st["status"] == "completed" and "__interrupt__" not in st
    assert count(engine, AppliedCredit, run_id) == 1


def test_big_credit_pauses_then_approval_applies_it_once():
    graph, engine = make(u("late_fee", 15.0), [good("15.00", "POL-5")])
    run_id, st = start_run(graph, engine, LATE, TEXTS[LATE], today=str(TODAY))
    assert "__interrupt__" in st and count(engine, AppliedCredit, run_id) == 0  # nothing yet
    with session_scope(engine) as s:
        assert s.get(Resolution, run_id).status == "pending_review"
    st = resume_run(graph, run_id, {"decision": "approve", "reviewer": "ameer"})
    assert st["status"] == "completed" and count(engine, AppliedCredit, run_id) == 1


def test_rejection_applies_nothing_and_hands_case_to_a_person():
    graph, engine = make(u("late_fee", 15.0), [good("15.00", "POL-5")])
    run_id, _ = start_run(graph, engine, LATE, TEXTS[LATE], today=str(TODAY))
    st = resume_run(graph, run_id, {"decision": "reject", "reviewer": "ameer",
                                    "reason": "customer already called"})
    assert st["status"] == "rejected" and count(engine, AppliedCredit, run_id) == 0
    with session_scope(engine) as s:
        ticket = s.scalar(select(Ticket).where(Ticket.run_id == run_id))
    assert ticket.queue == "manual_review" and "customer already called" in ticket.summary


def test_bad_first_draft_is_fixed_by_redraft():
    bad = {**good("2.67", "POL-4"), "credit_mentioned": 5.0}   # wrong amount
    graph, engine = make(u("outage_credit"), [bad, good("2.67", "POL-4")])
    run_id, st = start_run(graph, engine, OUTAGE, TEXTS[OUTAGE], today=str(TODAY))
    assert st["attempts"] == 2 and st["problems"] == [] and st["status"] == "completed"


def test_draft_failing_twice_goes_to_a_human_not_the_customer():
    bad = {**good("2.67", "POL-4"), "credit_mentioned": 5.0}
    graph, engine = make(u("outage_credit"), [bad, dict(bad)])
    run_id, st = start_run(graph, engine, OUTAGE, TEXTS[OUTAGE], today=str(TODAY))
    assert "__interrupt__" in st and st["problems"] and count(engine, AppliedCredit, run_id) == 0


def test_human_edit_with_invented_amount_is_sent_back():
    graph, engine = make(u("late_fee", 15.0), [good("15.00", "POL-5")])
    run_id, _ = start_run(graph, engine, LATE, TEXTS[LATE], today=str(TODAY))
    st = resume_run(graph, run_id, {"decision": "approve", "reviewer": "ameer",
                                    "reply": "We credited $99.00, next billing cycle."})
    assert "__interrupt__" in st and count(engine, AppliedCredit, run_id) == 0


def test_escalation_creates_supervisor_ticket_after_review():
    text = TEXTS["333bb0b9e8604097d6b700c7db8fe24c"]
    escalate_reply = {"customer_reply": "Sorry. A supervisor will review your case and contact "
                                        "you.", "internal_note": "n", "citations": ["POL-10"],
                      "credit_mentioned": None}
    graph, engine = make(u("duplicate_charge", legal=True), [escalate_reply])
    run_id, st = start_run(graph, engine, "333bb0b9e8604097d6b700c7db8fe24c", text,
                           today=str(TODAY))
    assert st["decision"]["action"] == "escalate" and "__interrupt__" in st
    resume_run(graph, run_id, {"decision": "approve", "reviewer": "supervisor"})
    with session_scope(engine) as s:
        ticket = s.scalar(select(Ticket).where(Ticket.run_id == run_id))
        assert ticket.queue == "supervisor"


def test_every_step_is_audited():
    graph, engine = make(u("outage_credit"), [good("2.67", "POL-4")])
    run_id, _ = start_run(graph, engine, OUTAGE, TEXTS[OUTAGE], today=str(TODAY))
    with session_scope(engine) as s:
        steps = [e.step for e in s.scalars(select(AuditEvent).where(AuditEvent.run_id == run_id)
                                           .order_by(AuditEvent.id))]
    assert steps == ["understand", "gather_evidence", "decide", "retrieve", "draft", "verify",
                     "route", "execute", "finalize"]


def test_same_complaint_twice_does_not_start_a_second_run():
    graph, engine = make(u("late_fee", 15.0), [good("15.00", "POL-5"), good("15.00", "POL-5")])
    first_id, _ = start_run(graph, engine, LATE, TEXTS[LATE], today=str(TODAY))
    second_id, st = start_run(graph, engine, LATE, TEXTS[LATE], today=str(TODAY))
    assert second_id == first_id and st["status"] == "duplicate"


def test_rejected_complaint_counts_as_handled():
    graph, engine = make(u("late_fee", 15.0), [good("15.00", "POL-5"), good("15.00", "POL-5")])
    first_id, _ = start_run(graph, engine, LATE, TEXTS[LATE], today=str(TODAY))
    resume_run(graph, first_id, {"decision": "reject", "reviewer": "ameer"})
    second_id, st = start_run(graph, engine, LATE, TEXTS[LATE], today=str(TODAY))
    assert second_id == first_id and st == {"status": "duplicate", "existing_status": "rejected"}

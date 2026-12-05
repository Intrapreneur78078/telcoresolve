"""The agent as a LangGraph state machine.

 understand -> gather_evidence -> decide -> retrieve -> draft -> verify --(problems, 1st try)--> draft
                                                                  |
                                                                route
                                     (auto / no money) ----------+---------- (human / supervisor /
                                            |                                  checks failed)
                                         execute <------ approve ------ human_review (PAUSES)
                                            |                         reject -> finalize
                                         finalize

State is saved after every step (checkpointer). A run paused for human review survives a
server restart and continues exactly where it stopped when the reviewer answers.
"""

import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy import select
from sqlalchemy.engine import Engine

from app.agent import actions
from app.agent.draft import Draft, write_draft
from app.agent.pipeline import gather_evidence, gather_knowledge
from app.agent.understand import Understanding, understand
from app.agent.verify import allowed_amounts_for, check_draft
from app.config import get_settings
from app.db import session_scope
from app.llm.groq import BudgetExceeded, GroqClient, LLMError
from app.models import Resolution
from app.policy import Decision, decide, load_facts
from app.privacy import mask
from app.rag.store import Hit, Retriever

MAX_DRAFTS = 2


class State(TypedDict, total=False):
    run_id: str
    complaint_id: str
    complaint: str
    today: str | None
    understanding: dict
    account_id: str | None
    evidence: str
    amounts: list[str]
    decision: dict
    knowledge: list[dict]
    draft: dict
    problems: list[str]
    attempts: int
    route: str               # auto | human
    review: dict
    status: str              # pending_review | completed | rejected | failed
    tokens_used: int
    llm_calls: list[dict]
    error: str


@dataclass
class Deps:
    """Everything the graph needs from outside. Tests pass fakes; production passes real ones."""
    engine: Engine
    make_llm: Callable[[int], GroqClient]       # budget -> client
    retriever: Retriever
    fetch_label: Callable[[str], list[Hit]]


def _decision(state: State) -> Decision:
    d = state["decision"]
    return Decision(d["action"], Decimal(d["credit"]), d["approval"], d["policy"], d["reasons"])


def build_graph(deps: Deps, checkpointer=None):
    budget = get_settings().llm_max_tokens_per_run

    def llm_for(state: State) -> GroqClient:
        return deps.make_llm(max(budget - state.get("tokens_used", 0), 1))

    def record_llm(state: State, llm: GroqClient) -> dict:
        return {"tokens_used": state.get("tokens_used", 0) + llm.tokens_used,
                "llm_calls": state.get("llm_calls", []) + llm.calls}

    def log(state: State, step: str, detail: dict) -> None:
        actions.audit(deps.engine, state["run_id"], step, detail)

    # ---------------- nodes ----------------

    def n_understand(state: State) -> dict:
        llm = llm_for(state)
        u, version, masked_counts = understand(llm, state["complaint"])
        log(state, "understand", {"prompt": version, "masked": masked_counts, **u.model_dump()})
        actions.save_resolution(deps.engine, state["run_id"], complaint_id=state["complaint_id"],
                                status="running", issue_type=u.issue_type)
        return {"understanding": u.model_dump(), **record_llm(state, llm)}

    def n_gather(state: State) -> dict:
        account_id, evidence, amounts = gather_evidence(deps.engine, state["complaint_id"])
        log(state, "gather_evidence", {"account_id": account_id, "evidence": evidence})
        return {"account_id": account_id, "evidence": evidence, "amounts": [str(a) for a in amounts]}

    def n_decide(state: State) -> dict:
        u = Understanding(**state["understanding"])
        facts = None
        if state.get("account_id"):
            with session_scope(deps.engine) as s:
                facts = load_facts(s, state["account_id"])
        today = None
        if state.get("today"):
            from datetime import date
            today = date.fromisoformat(state["today"])
        d = decide(u.issue_type, state["complaint"], facts,
                   auto_limit=Decimal(str(get_settings().auto_approve_limit_usd)), today=today,
                   llm_says_legal=u.mentions_legal_action)
        out = {**asdict(d), "credit": str(d.credit)}
        log(state, "decide", out)
        actions.save_resolution(deps.engine, state["run_id"], action=d.action, credit=d.credit,
                                approval=d.approval, policy=d.policy)
        return {"decision": out}

    def n_retrieve(state: State) -> dict:
        u = Understanding(**state["understanding"])
        hits, notes = gather_knowledge(deps.fetch_label, deps.retriever, _decision(state),
                                       u.search_query)
        log(state, "retrieve", {"query": u.search_query, "labels": [h.label for h in hits],
                                "notes": notes})
        return {"knowledge": [asdict(h) for h in hits]}

    def n_draft(state: State) -> dict:
        llm = llm_for(state)
        masked, _ = mask(state["complaint"])
        feedback = state.get("problems") or None
        draft, version = write_draft(llm, masked, _decision(state), state["evidence"],
                                     [Hit(**h) for h in state["knowledge"]], feedback)
        attempts = state.get("attempts", 0) + 1
        log(state, "draft", {"prompt": version, "attempt": attempts, **draft.model_dump()})
        return {"draft": draft.model_dump(), "attempts": attempts, **record_llm(state, llm)}

    def n_verify(state: State) -> dict:
        u = Understanding(**state["understanding"])
        decision = _decision(state)
        allowed = allowed_amounts_for(decision, {Decimal(a) for a in state["amounts"]},
                                      u.disputed_amount)
        problems = check_draft(Draft(**state["draft"]), decision,
                               {h["label"] for h in state["knowledge"]}, allowed)
        log(state, "verify", {"attempt": state["attempts"], "problems": problems})
        return {"problems": problems}

    def n_route(state: State) -> dict:
        d = state["decision"]
        needs_human = bool(state["problems"]) or d["approval"] in ("human", "supervisor")
        route = "human" if needs_human else "auto"
        reason = ("checks failed after redraft" if state["problems"]
                  else f"approval level {d['approval']}")
        log(state, "route", {"route": route, "reason": reason})
        if route == "human":
            actions.save_resolution(deps.engine, state["run_id"], status="pending_review",
                                    reply=state["draft"]["customer_reply"])
        return {"route": route, "status": "pending_review" if route == "human" else "running"}

    def n_human_review(state: State) -> dict:
        # PAUSE: the graph stops here and saves its state. It continues when the API calls
        # graph.invoke(Command(resume={...}), config) with the reviewer's answer.
        answer = interrupt({
            "run_id": state["run_id"],
            "decision": state["decision"],
            "draft": state["draft"],
            "problems": state.get("problems", []),
            "evidence": state["evidence"],
        })
        review = {"decision": answer.get("decision", "reject"),
                  "reviewer": answer.get("reviewer", "unknown"),
                  "reason": answer.get("reason") or "",
                  "reply": answer.get("reply") or state["draft"]["customer_reply"]}
        if review["decision"] == "approve" and review["reply"] != state["draft"]["customer_reply"]:
            # The human edited the reply: the same safety checks apply to humans' edits.
            u = Understanding(**state["understanding"])
            decision = _decision(state)
            edited = Draft(**{**state["draft"], "customer_reply": review["reply"]})
            problems = check_draft(edited, decision, {h["label"] for h in state["knowledge"]},
                                   allowed_amounts_for(decision, {Decimal(a) for a in
                                                                  state["amounts"]},
                                                       u.disputed_amount))
            if problems:
                log(state, "human_review", {"edited_reply_rejected": problems, **review})
                return {"problems": problems, "review": {**review, "decision": "needs_changes"}}
        log(state, "human_review", review)
        return {"review": review, "problems": []}

    def n_execute(state: State) -> dict:
        d, run_id = state["decision"], state["run_id"]
        reply = state.get("review", {}).get("reply") or state["draft"]["customer_reply"]
        done = {}
        if d["action"] == "credit":
            done["credit_applied"] = actions.apply_credit(deps.engine, run_id, state["account_id"],
                                                          Decimal(d["credit"]))
        elif d["action"] in ("ticket", "escalate"):
            queue = "supervisor" if d["action"] == "escalate" else "billing_team"
            done["ticket_created"] = actions.create_ticket(
                deps.engine, run_id, state.get("account_id"), queue,
                state["understanding"]["summary"])
        done["reply_sent"] = True  # demo: the reply is recorded; a real system would post it
        log(state, "execute", {"action": d["action"], **done})
        actions.save_resolution(deps.engine, run_id, status="completed", reply=reply,
                                reviewer=state.get("review", {}).get("reviewer", "auto"))
        return {"status": "completed"}

    def n_finalize(state: State) -> dict:
        status = state.get("status")
        if state.get("review", {}).get("decision") == "reject":
            # Reject = "the AI got this wrong, a person will handle it". The complaint gets an
            # owner: a manual-review ticket, so the customer is not left without an answer.
            status = "rejected"
            review = state["review"]
            actions.create_ticket(
                deps.engine, state["run_id"], state.get("account_id"), "manual_review",
                f"Rejected by {review['reviewer']}: {review.get('reason') or 'no reason given'}"
                f" | {state['understanding']['summary']}")
            actions.save_resolution(deps.engine, state["run_id"], status="rejected",
                                    reviewer=review["reviewer"])
        log(state, "finalize", {"status": status, "tokens_used": state.get("tokens_used", 0)})
        return {"status": status}

    # ---------------- edges ----------------

    def after_verify(state: State) -> str:
        return "draft" if state["problems"] and state["attempts"] < MAX_DRAFTS else "route"

    def after_route(state: State) -> str:
        return "human_review" if state["route"] == "human" else "execute"

    def after_review(state: State) -> str:
        decision = state["review"]["decision"]
        if decision == "approve":
            return "execute"
        if decision == "needs_changes":
            return "human_review"       # ask the reviewer again, showing what failed
        return "finalize"               # rejected

    g = StateGraph(State)
    for name, fn in [("understand", n_understand), ("gather_evidence", n_gather),
                     ("decide", n_decide), ("retrieve", n_retrieve), ("draft", n_draft),
                     ("verify", n_verify), ("route", n_route), ("human_review", n_human_review),
                     ("execute", n_execute), ("finalize", n_finalize)]:
        g.add_node(name, fn)
    g.add_edge(START, "understand")
    g.add_edge("understand", "gather_evidence")
    g.add_edge("gather_evidence", "decide")
    g.add_edge("decide", "retrieve")
    g.add_edge("retrieve", "draft")
    g.add_edge("draft", "verify")
    g.add_conditional_edges("verify", after_verify, ["draft", "route"])
    g.add_conditional_edges("route", after_route, ["human_review", "execute"])
    g.add_conditional_edges("human_review", after_review, ["execute", "human_review", "finalize"])
    g.add_edge("execute", "finalize")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer)


def start_run(graph, engine: Engine, complaint_id: str, complaint: str,
              today: str | None = None) -> tuple[str, dict]:
    """Start a run. Returns (run_id, state). If it paused, state has '__interrupt__'.

    Idempotent per complaint: if this complaint already has a run that is in progress,
    waiting for review, completed or rejected (= handed to a person), we return that run
    instead of starting a second one (a second run could credit the same customer twice)."""
    existing = active_run_for(engine, complaint_id)
    if existing:
        return existing.run_id, {"status": "duplicate", "existing_status": existing.status}
    run_id = f"run-{uuid.uuid4().hex[:12]}"
    config = {"configurable": {"thread_id": run_id}}
    try:
        state = graph.invoke({"run_id": run_id, "complaint_id": complaint_id,
                              "complaint": complaint, "today": today}, config)
    except (LLMError, BudgetExceeded) as exc:
        # The AI part failed (provider down, budget used up): never guess an answer.
        # Record the failure so a human picks the complaint up manually.
        actions.save_resolution(engine, run_id, complaint_id=complaint_id, status="failed")
        actions.audit(engine, run_id, "failed", {"error": str(exc)})
        state = {"status": "failed", "error": str(exc)}
    return run_id, state


def active_run_for(engine: Engine, complaint_id: str):
    with session_scope(engine) as s:
        return s.scalar(select(Resolution).where(
            Resolution.complaint_id == complaint_id,
            # Every status except "failed" means a person or the agent owns this complaint.
            # "failed" = the AI never finished (provider down), so a retry is allowed.
            Resolution.status.in_(["running", "pending_review", "completed", "rejected"])))


def resume_run(graph, run_id: str, answer: dict[str, Any]) -> dict:
    """Continue a paused run with the reviewer's answer."""
    return graph.invoke(Command(resume=answer), {"configurable": {"thread_id": run_id}})

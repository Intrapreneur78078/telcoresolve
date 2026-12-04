"""Helper steps used by the agent graph (app/agent/graph.py)."""

from collections.abc import Callable
from decimal import Decimal

from sqlalchemy.engine import Engine

from app.agent.draft import format_evidence, money_set
from app.db import session_scope
from app.policy import Decision
from app.rag.store import Hit, Retriever
from app.tools import find_account, get_bills, get_outages, get_payments

POLICY_DOC = "internal-policy"


def gather_evidence(engine: Engine, complaint_id: str) -> tuple[str | None, str, list[Decimal]]:
    """Call the read-only tools. Returns (account_id or None, evidence text, allowed amounts)."""
    with session_scope(engine) as s:
        acc = find_account(s, complaint_id)
        if acc is None:
            return None, "No account records found.", []
        bills, outages = get_bills(s, acc.account_id), get_outages(s, acc.account_id)
        payments = get_payments(s, acc.account_id)
    amounts = money_set([ln.amount for b in bills for ln in b.lines]
                        + [b.total for b in bills] + [acc.monthly_price])
    return acc.account_id, format_evidence(bills, outages, payments), sorted(amounts)


def gather_knowledge(fetch_label: Callable[[str], list[Hit]], retriever: Retriever,
                     decision: Decision, query: str) -> tuple[list[Hit], list[str]]:
    """Policy sections by DIRECT lookup (we know which ones); regulations and FCC guidance by
    search, with the policy document filtered out of the search (it is already included)."""
    hits = fetch_label(decision.policy)
    if decision.action == "credit":
        hits += fetch_label("POL-12")   # timing commitment for credits
    result = retriever.search(query, exclude_doc=POLICY_DOC)
    return hits + result.hits, result.notes

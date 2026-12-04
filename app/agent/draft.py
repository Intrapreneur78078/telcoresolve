"""Agent step: the LLM writes the reply; code builds its inputs and checks its output."""

import re
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from app.llm.groq import GroqClient
from app.policy import Decision
from app.rag.store import Hit
from app.tools import BillView, OutageView, PaymentView

PROMPT_FILE = Path("prompts/draft.md")


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_reply: str
    internal_note: str
    citations: list[str]
    credit_mentioned: float | None


@lru_cache
def load_prompt() -> tuple[str, str]:
    text = PROMPT_FILE.read_text(encoding="utf-8")
    version = re.search(r"version:\s*(\d+)", text).group(1)
    return text, f"draft-v{version}"


def format_evidence(bills: list[BillView], outages: list[OutageView],
                    payments: list[PaymentView]) -> str:
    out = []
    for b in bills:
        out.append(f"Bill {b.period} (due {b.due_date}), total ${b.total}:")
        out += [f"  - {ln.description} [{ln.category}] ${ln.amount}"
                + ("" if ln.authorized else " (NO authorization record)") for ln in b.lines]
    out += [f"Outage: {o.hours} hours ({o.note})" for o in outages]
    out += [f"Payment for {p.bill_id.split('-')[-1]}: ${p.amount}, "
            f"{abs(p.days_after_due)} days {'late' if p.days_after_due > 0 else 'early'}"
            for p in payments]
    return "\n".join(out) or "No account records found."


def format_decision(d: Decision) -> str:
    return (f"action: {d.action}\ncredit: ${d.credit}\napproval: {d.approval}\n"
            f"policy: {d.policy}\nreasons: " + "; ".join(d.reasons))


def format_knowledge(hits: list[Hit]) -> str:
    return "\n\n".join(f"[{h.label}]\n" + h.text.split("\n", 1)[-1] for h in hits)


def write_draft(llm: GroqClient, masked_complaint: str, decision: Decision, evidence: str,
                knowledge: list[Hit], feedback: list[str] | None = None) -> tuple[Draft, str]:
    system, version = load_prompt()
    user = (f"<complaint>\n{masked_complaint}\n</complaint>\n\n"
            f"<decision>\n{format_decision(decision)}\n</decision>\n\n"
            f"<evidence>\n{evidence}\n</evidence>\n\n"
            f"<knowledge>\n{format_knowledge(knowledge)}\n</knowledge>")
    if feedback:  # second attempt: tell the model exactly what the checks rejected
        user += ("\n\nYour previous draft FAILED these checks. Fix every one:\n- "
                 + "\n- ".join(feedback))
    return llm.structured(system, user, Draft, step="draft" if not feedback else "redraft",
                          max_tokens=1500), version


def money_set(values) -> set[Decimal]:
    return {Decimal(str(v)).quantize(Decimal("0.01")) for v in values if v is not None}

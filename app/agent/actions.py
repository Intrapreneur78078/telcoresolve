"""The only code that CHANGES things (credits, tickets, records). Called after approval.

Idempotent: running an action twice for the same run has the same effect as once
(a double-click on "Approve" or a retried request must never credit twice).
"""

import json
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.engine import Engine

from app.db import session_scope
from app.models import AppliedCredit, AuditEvent, Resolution, Ticket


def audit(engine: Engine, run_id: str, step: str, detail: dict) -> None:
    with session_scope(engine) as s:
        s.add(AuditEvent(run_id=run_id, step=step,
                         detail=json.dumps(detail, default=str)[:4000]))


def save_resolution(engine: Engine, run_id: str, **fields) -> None:
    """Create or update the run's record (upsert by run_id)."""
    with session_scope(engine) as s:
        row = s.get(Resolution, run_id)
        if row is None:
            row = Resolution(run_id=run_id, **fields)
            s.add(row)
        else:
            for k, v in fields.items():
                setattr(row, k, v)
            row.updated_at = datetime.utcnow()


def apply_credit(engine: Engine, run_id: str, account_id: str, amount: Decimal) -> bool:
    """Apply a credit once. Returns True if applied now, False if it already existed."""
    with session_scope(engine) as s:
        if s.scalar(select(AppliedCredit).where(AppliedCredit.run_id == run_id)):
            return False
        s.add(AppliedCredit(run_id=run_id, account_id=account_id, amount=amount))
        return True


def create_ticket(engine: Engine, run_id: str, account_id: str | None, queue: str,
                  summary: str) -> bool:
    with session_scope(engine) as s:
        if s.scalar(select(Ticket).where(Ticket.run_id == run_id)):
            return False
        s.add(Ticket(run_id=run_id, account_id=account_id, queue=queue, summary=summary[:500]))
        return True

"""Answer a paused run as the human reviewer.
Run: uv run python scripts/review.py <run_id> approve|reject [reviewer name]"""

import sys

from sqlalchemy import select

from app.agent.graph import resume_run
from app.agent.runtime import open_graph
from app.db import session_scope
from app.models import AppliedCredit, AuditEvent, Resolution

run_id, decision = sys.argv[1], sys.argv[2]
reviewer = sys.argv[3] if len(sys.argv) > 3 else "ameer"

with open_graph() as (graph, deps):
    st = resume_run(graph, run_id, {"decision": decision, "reviewer": reviewer})
    print(f"STATUS: {st.get('status')}")
    with session_scope(deps.engine) as s:
        res = s.get(Resolution, run_id)
        credit = s.scalar(select(AppliedCredit).where(AppliedCredit.run_id == run_id))
        steps = [e.step for e in s.scalars(select(AuditEvent).where(AuditEvent.run_id == run_id)
                                           .order_by(AuditEvent.id))]
        print(f"RESOLUTION: {res.status} | action {res.action} ${res.credit} | reviewer {res.reviewer}")
        print(f"CREDIT APPLIED: {credit.amount if credit else 'none'}")
        print(f"AUDIT TRAIL: {' -> '.join(steps)}")

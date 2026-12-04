"""Run the agent graph on one complaint from the sample.
Run: uv run python scripts/run_one.py a4e6c8ab      (any unique start of a complaint id)
If the run pauses for human review, approve/reject it with scripts/review.py."""

import json
import sys

from app.agent.graph import start_run
from app.agent.runtime import open_graph
from app.seed import TODAY

prefix = sys.argv[1]
row = next(r for r in map(json.loads, open("data/complaints_sample.jsonl", encoding="utf-8"))
           if r["id"].startswith(prefix))
print(f"COMPLAINT [{row['company']}]: {row['complaint'][:200]}\n")

with open_graph() as (graph, deps):
    run_id, st = start_run(graph, deps.engine, row["id"], row["complaint"], today=str(TODAY))

if st.get("status") == "duplicate":
    print(f"ALREADY HANDLED: this complaint has run {run_id} ({st['existing_status']}). "
          f"No second run started.")
    sys.exit(0)
if st.get("status") == "failed":
    print(f"RUN {run_id} FAILED SAFELY: {st['error']}")
    sys.exit(1)
u, d = st["understanding"], st["decision"]
print(f"RUN {run_id}")
print(f"UNDERSTOOD: {u['issue_type']} | query: {u['search_query']}")
print(f"DECISION: {d['action']} ${d['credit']} approval={d['approval']} {d['policy']}")
print(f"KNOWLEDGE: {[h['label'] for h in st['knowledge']]}")
print(f"DRAFT (attempt {st['attempts']}): {st['draft']['customer_reply']}")
print(f"CHECKS: {st['problems'] or 'PASSED'}")
print(f"TOKENS: {st.get('tokens_used')}")
if "__interrupt__" in st:
    print(f"\nPAUSED for human review. Approve or reject with:\n"
          f"  uv run python scripts/review.py {run_id} approve\n"
          f"  uv run python scripts/review.py {run_id} reject")
else:
    print(f"\nSTATUS: {st['status']} (no human needed)")

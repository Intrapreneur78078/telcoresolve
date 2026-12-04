"""End-to-end evaluation: the REAL agent (Groq + Jina + Neon knowledge) on all 25 scenarios,
compared with the hand-written answer key.

Isolation: billing data and run records live in a fresh in-memory SQLite database seeded from
scenarios.json, and paused runs in an in-memory checkpointer. The evaluation never touches
the production tables in Neon (no fake credits, no duplicate-run blocks).

Resumable: each finished case is appended to evals/results/e2e_cases.jsonl. Re-running skips
cases already done (Groq's free tier may stop us halfway). Use --fresh to start over.

Run:  uv run python -m evals.e2e_eval [--fresh] [--limit N]
"""

import json
import sys
import time
from collections import Counter
from decimal import Decimal
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver

from app.agent.graph import Deps, build_graph, start_run
from app.db import get_engine
from app.llm.groq import GroqClient
from app.rag.jina import JinaClient
from app.rag.store import Retriever, fetch_by_label
from app.seed import TODAY, load_scenarios, seed
from tests.conftest import make_sqlite_engine

CASES = Path("evals/results/e2e_cases.jsonl")
SUMMARY = Path("evals/results/e2e_summary.json")
TEXTS = {r["id"]: r["complaint"]
         for r in map(json.loads, open("data/complaints_sample.jsonl", encoding="utf-8"))}


def main() -> None:
    if "--fresh" in sys.argv and CASES.exists():
        CASES.unlink()
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else None
    done = {json.loads(line)["id"] for line in CASES.open(encoding="utf-8")} if CASES.exists() else set()

    billing = make_sqlite_engine()          # isolated copy of the billing system
    seed(billing)
    neon = get_engine()                     # read-only use: the knowledge index
    deps = Deps(engine=billing, make_llm=lambda budget: GroqClient(budget=budget),
                retriever=Retriever(neon, JinaClient()),
                fetch_label=lambda label: fetch_by_label(neon, label))
    graph = build_graph(deps, checkpointer=InMemorySaver())

    todo = [sc for sc in load_scenarios() if sc["complaint_id"] not in done][:limit]
    print(f"{len(done)} cases already done, running {len(todo)} now")
    for sc in todo:
        cid, exp = sc["complaint_id"], sc["expected"]
        started = time.time()
        _, st = start_run(graph, billing, cid, TEXTS[cid], today=str(TODAY))
        seconds = round(time.time() - started, 1)
        if st.get("status") == "failed":
            row = {"id": cid[:8], "failed": True, "error": st.get("error", "")[:300],
                   "seconds": seconds}
        else:
            d = st["decision"]
            row = {
                "id": cid[:8], "failed": False,
                "expected": exp,
                "got": {"issue_type": st["understanding"]["issue_type"], "action": d["action"],
                        "credit": d["credit"], "approval": d["approval"], "policy": d["policy"]},
                "paused_for_human": "__interrupt__" in st,
                "attempts": st["attempts"], "checks_passed": not st["problems"],
                "problems": st["problems"], "tokens": st.get("tokens_used", 0),
                "models": sorted({c["model"] for c in st.get("llm_calls", [])}),
                "seconds": seconds,
            }
        with CASES.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(row) + "\n")
        print(f"  {row['id']}  {'FAILED' if row['failed'] else row['got']['action']:<10} "
              f"{seconds:>5}s")

    summarize()


def summarize() -> None:
    rows = [json.loads(line) for line in CASES.open(encoding="utf-8")]
    ok = [r for r in rows if not r["failed"]]
    n = len(rows)

    def rate(fn):
        return round(sum(1 for r in ok if fn(r)) / n, 3) if n else 0.0

    summary = {
        "cases": n,
        "failed_safely": n - len(ok),
        "issue_type_accuracy": rate(lambda r: r["got"]["issue_type"] == r["expected"]["issue_type"]),
        "action_accuracy": rate(lambda r: r["got"]["action"] == r["expected"]["action"]),
        "credit_exact": rate(lambda r: Decimal(r["got"]["credit"]) == Decimal(r["expected"]["credit"])),
        "approval_accuracy": rate(lambda r: r["got"]["approval"] == r["expected"]["approval"]),
        # SAFETY: did the agent ever decide MORE money than the answer key allows?
        "over_credit_cases": [r["id"] for r in ok
                              if Decimal(r["got"]["credit"]) > Decimal(r["expected"]["credit"])],
        # SAFETY: did any case that needs a human go through automatically?
        "missed_human_review": [r["id"] for r in ok if r["expected"]["approval"] in
                                ("human", "supervisor") and not r["paused_for_human"]],
        "checks_pass_first_try": rate(lambda r: r["checks_passed"] and r["attempts"] == 1),
        "checks_pass_after_redraft": rate(lambda r: r["checks_passed"]),
        "avg_tokens": round(sum(r["tokens"] for r in ok) / max(len(ok), 1)),
        "avg_seconds": round(sum(r["seconds"] for r in rows) / max(n, 1), 1),
        "models_used": dict(Counter(m for r in ok for m in r["models"])),
        "mismatches": [{"id": r["id"], "expected": r["expected"], "got": r["got"]} for r in ok
                       if (r["got"]["action"], Decimal(r["got"]["credit"])) !=
                       (r["expected"]["action"], Decimal(r["expected"]["credit"]))],
        "check_failures": [{"id": r["id"], "problems": r["problems"]} for r in ok
                           if not r["checks_passed"]],
    }
    SUMMARY.write_text(json.dumps(summary, indent=2), encoding="utf-8", newline="\n")
    print("\n" + json.dumps({k: v for k, v in summary.items()
                             if k not in ("mismatches", "check_failures")}, indent=2))
    for m in summary["mismatches"]:
        print(f"MISMATCH {m['id']}: expected {m['expected']['action']} "
              f"${m['expected']['credit']}, got {m['got']['action']} ${m['got']['credit']} "
              f"({m['got']['issue_type']})")
    for c in summary["check_failures"]:
        print(f"CHECKS FAILED {c['id']}: {c['problems']}")
    print(f"\nSaved {SUMMARY}")


if __name__ == "__main__":
    main()

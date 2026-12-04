"""Run the LLM understanding step on the 25 scenarios and on the retrieval gold set.

Run: uv run python -m evals.understand_eval
Reports:
  - issue-type accuracy vs the hand-written answer key, with every mistake listed
  - legal-action flag: LLM vs our escalation word filter
  - retrieval hit@5 using the LLM's rewritten search_query instead of the raw tweet
"""

import json
import sys
import time
from pathlib import Path

from app.agent.understand import understand
from app.db import get_engine
from app.llm.groq import GroqClient
from app.policy import needs_escalation
from app.rag.jina import JinaClient
from app.rag.store import Retriever
from app.seed import load_scenarios
from evals.retrieval_eval import score

OUT_DIR = Path("evals/results")
TEXTS = {r["id"]: r["complaint"]
         for r in map(json.loads, open("data/complaints_sample.jsonl", encoding="utf-8"))}


def main() -> None:
    llm = GroqClient(budget=10**9)  # eval run: no per-run budget
    rows, correct, legal_disagree, started = [], 0, [], time.time()
    for sc in load_scenarios():
        text = TEXTS[sc["complaint_id"]]
        u, version, _ = understand(llm, text)
        ok = u.issue_type == sc["expected"]["issue_type"]
        correct += ok
        if u.mentions_legal_action != needs_escalation(text):
            legal_disagree.append(sc["complaint_id"][:8])
        rows.append({"id": sc["complaint_id"][:8], "expected": sc["expected"]["issue_type"],
                     "got": u.issue_type, "ok": ok, "query": u.search_query,
                     "amount": u.disputed_amount, "legal": u.mentions_legal_action})
    n = len(rows)
    print(f"Prompt {version}: issue-type accuracy {correct}/{n} = {correct / n:.2f}")
    for r in rows:
        if not r["ok"]:
            print(f"  WRONG {r['id']}: expected {r['expected']}, got {r['got']}")
    print(f"Legal flag disagreements (LLM vs word filter): {legal_disagree or 'none'}")

    # Retrieval with rewritten queries, on the real-complaint part of the gold set
    table = {}
    if "--skip-retrieval" in sys.argv:
        gold = []
    else:
        gold = [g for g in json.loads(Path("evals/retrieval_gold.json").read_text(encoding="utf-8"))
                ["items"] if g["kind"] == "real complaint"]
    retriever = Retriever(get_engine(), JinaClient())
    if gold:
        print(f"\nRetrieval on {len(gold)} real complaints: raw tweet vs rewritten query (hit@5)")
    for mode in (["vector", "hybrid", "hybrid+rerank"] if gold else []):
        raw_hits = rew_hits = 0
        for g in gold:
            u, _, _ = understand(llm, g["query"])
            rel = set(g["relevant"])
            raw_hits += score([h.label for h in retriever.search(g["query"], mode).hits], rel)[1]
            rew_hits += score([h.label for h in retriever.search(u.search_query, mode).hits], rel)[1]
        table[mode] = {"raw": raw_hits / len(gold), "rewritten": rew_hits / len(gold)}
        print(f"  {mode:<15} raw {table[mode]['raw']:.2f}  ->  rewritten {table[mode]['rewritten']:.2f}")

    print(f"\nGroq tokens: {llm.tokens_used:,} | {time.time() - started:.0f}s total")
    out = OUT_DIR / f"{version}.json"   # one file per prompt version: compare v1 vs v2
    out.write_text(json.dumps({"prompt": version, "accuracy": correct / n, "rows": rows,
                               "legal_disagree": legal_disagree, "retrieval": table}, indent=2),
                   encoding="utf-8", newline="\n")
    print(f"Saved {out}")


if __name__ == "__main__":
    main()

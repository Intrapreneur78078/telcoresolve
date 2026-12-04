"""Measure search quality for each retrieval mode on the hand-written gold set.

Run: uv run python -m evals.retrieval_eval
Metrics (per mode):
  hit@1  - share of queries whose FIRST result is relevant
  hit@5  - share of queries with at least one relevant result in the top 5
  MRR    - mean reciprocal rank: 1/(position of first relevant result), 0 if none in top 5
"""

import json
import time
from pathlib import Path

from app.db import get_engine
from app.rag.jina import JinaClient
from app.rag.store import Retriever

GOLD = Path("evals/retrieval_gold.json")
OUT = Path("evals/results/retrieval.json")
MODES = ["keyword", "vector", "hybrid", "hybrid+rerank"]


def score(labels: list[str], relevant: set[str]) -> tuple[float, float, float]:
    ranks = [i for i, label in enumerate(labels, start=1) if label in relevant]
    first = ranks[0] if ranks else None
    return (1.0 if first == 1 else 0.0,
            1.0 if first else 0.0,
            1.0 / first if first else 0.0)


def main() -> None:
    items = json.loads(GOLD.read_text(encoding="utf-8"))["items"]
    jina = JinaClient()
    retriever = Retriever(get_engine(), jina)
    report: dict = {}
    for mode in MODES:
        totals, misses, started, tokens_before = [0.0, 0.0, 0.0], [], time.time(), jina.tokens_used
        for it in items:
            res = retriever.search(it["query"], mode=mode)
            labels = [h.label for h in res.hits]
            s = score(labels, set(it["relevant"]))
            totals = [a + b for a, b in zip(totals, s, strict=True)]
            if not s[1]:
                misses.append({"id": it["id"], "got": labels[:3], "wanted": it["relevant"]})
        n = len(items)
        report[mode] = {"hit@1": round(totals[0] / n, 3), "hit@5": round(totals[1] / n, 3),
                        "mrr": round(totals[2] / n, 3), "misses": misses,
                        "avg_seconds": round((time.time() - started) / n, 2),
                        "jina_tokens": jina.tokens_used - tokens_before}

    print(f"{'mode':<15}{'hit@1':>8}{'hit@5':>8}{'MRR':>8}{'sec/query':>11}{'tokens':>9}")
    for mode, r in report.items():
        print(f"{mode:<15}{r['hit@1']:>8.2f}{r['hit@5']:>8.2f}{r['mrr']:>8.2f}"
              f"{r['avg_seconds']:>11.2f}{r['jina_tokens']:>9,}")
    kinds = sorted({it["kind"] for it in items})
    print("\nhit@5 by query kind:")
    for mode, r in report.items():
        parts = []
        for kind in kinds:
            ids = [it["id"] for it in items if it["kind"] == kind]
            missed = sum(1 for m in r["misses"] if m["id"] in ids)
            parts.append(f"{kind}: {(len(ids) - missed) / len(ids):.2f}")
        print(f"  {mode:<15}" + "   ".join(parts))
    for mode, r in report.items():
        for m in r["misses"]:
            print(f"  [{mode}] MISS {m['id']}: wanted {m['wanted']}, got {m['got']}")
    OUT.write_text(json.dumps(report, indent=2), encoding="utf-8", newline="\n")
    print(f"\nSaved {OUT}")


if __name__ == "__main__":
    main()

import json

from app.rag.chunking import build_chunks
from evals.retrieval_eval import score


def test_score_first_hit():
    assert score(["POL-2", "x"], {"POL-2"}) == (1.0, 1.0, 1.0)


def test_score_third_position():
    hit1, hit5, mrr = score(["a", "b", "POL-4"], {"POL-4"})
    assert (hit1, hit5, round(mrr, 3)) == (0.0, 1.0, 0.333)


def test_score_miss():
    assert score(["a", "b"], {"POL-9"}) == (0.0, 0.0, 0.0)


def test_gold_labels_exist_in_index():
    labels = {c.label for c in build_chunks()}
    gold = json.load(open("evals/retrieval_gold.json", encoding="utf-8"))["items"]
    unknown = [(g["id"], r) for g in gold for r in g["relevant"] if r not in labels]
    assert unknown == []  # a typo in the gold set would silently score 0

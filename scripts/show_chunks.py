"""Print chunk statistics and a few examples. Run: uv run python scripts/show_chunks.py"""

from collections import Counter

from app.rag.chunking import build_chunks

chunks = build_chunks()
sizes = [len(c.text) for c in chunks]
print(f"{len(chunks)} chunks | min {min(sizes)} | avg {sum(sizes) // len(sizes)} | max {max(sizes)} chars")
for doc, n in Counter(c.doc_id for c in chunks).items():
    print(f"  {doc:<32} {n} chunks")
for c in [chunks[0], next(c for c in chunks if c.label.startswith("47 CFR 76.309(c)(3)")),
          next(c for c in chunks if c.doc_id == "fcc-understanding-your-bill")]:
    print(f"\n--- {c.chunk_id}  [{c.label}]\n{c.text[:400]}")

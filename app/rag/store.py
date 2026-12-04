"""Knowledge search in Postgres (Neon): vector search + keyword search + reranking.

  question --> [vector search: top 20 by meaning] --\
           --> [keyword search: top 20 by words]  ----> RRF merge --> rerank (Jina) --> top 5

- Vector search finds passages that MEAN the same thing ("money back" ~ "credit").
- Keyword search finds exact terms vectors can miss ("76.309", "cramming", "ExtremeHD").
- RRF (Reciprocal Rank Fusion) merges the two ranked lists without comparing their scores.
- The reranker reads question + passage together and re-orders the best candidates.
If the reranker fails, we return the RRF order and mark the result as degraded.
"""

import logging
from dataclasses import dataclass, field

from pgvector.sqlalchemy import Vector
from sqlalchemy import Computed, Index, String, Text, cast, func, select, text
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from app.config import get_settings
from app.rag.chunking import build_chunks
from app.rag.jina import JinaClient, JinaError

log = logging.getLogger(__name__)
DIM = get_settings().embedding_dim


class RagBase(DeclarativeBase):
    """Separate from the billing tables: these use Postgres-only types (vector, tsvector)."""


class KnowledgeChunk(RagBase):
    __tablename__ = "knowledge_chunks"
    chunk_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    doc_id: Mapped[str] = mapped_column(String(60))
    doc_title: Mapped[str] = mapped_column(String(200))
    url: Mapped[str] = mapped_column(String(300))
    label: Mapped[str] = mapped_column(String(200))
    text: Mapped[str] = mapped_column(Text)
    embedding = mapped_column(Vector(DIM))
    # Postgres keeps this keyword index up to date by itself.
    tsv = mapped_column(TSVECTOR, Computed("to_tsvector('english', text)", persisted=True))

    __table_args__ = (
        Index("ix_chunks_tsv", "tsv", postgresql_using="gin"),
        Index("ix_chunks_embedding", "embedding", postgresql_using="hnsw",
              postgresql_with={"m": 16, "ef_construction": 64},
              postgresql_ops={"embedding": "vector_cosine_ops"}),
    )


# ---------- building the index ----------

def build_index(engine: Engine, jina: JinaClient) -> int:
    """Embed every chunk and (re)write the knowledge table. Safe to run again."""
    chunks = build_chunks()
    vectors = jina.embed([c.text for c in chunks], task="retrieval.passage")
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    RagBase.metadata.create_all(engine)
    with Session(engine) as s, s.begin():   # one transaction: old index stays until new is ready
        s.query(KnowledgeChunk).delete()
        s.add_all(KnowledgeChunk(**c.to_dict(), embedding=v) for c, v in zip(chunks, vectors, strict=True))
    return len(chunks)


# ---------- searching ----------

@dataclass
class Hit:
    chunk_id: str
    doc_title: str
    url: str
    label: str
    text: str
    score: float          # rerank score if reranked, else RRF score


@dataclass
class SearchResult:
    hits: list[Hit]
    mode: str             # "hybrid+rerank" | "hybrid" (rerank failed) | ...
    degraded: bool = False
    notes: list[str] = field(default_factory=list)


def rrf(rankings: list[list[str]], k: int = 60,
        weights: list[float] | None = None) -> list[tuple[str, float]]:
    """Reciprocal Rank Fusion: score = sum of weight / (k + rank) over every list an item is in.

    Items ranked high in BOTH lists win. k=60 is the standard value from the original paper;
    it stops the #1 item of one list from dominating everything. `weights` lets a more
    reliable list count more (we measured keyword search to be weak on messy complaints).
    """
    weights = weights or [1.0] * len(rankings)
    scores: dict[str, float] = {}
    for ranking, w in zip(rankings, weights, strict=True):
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + w / (k + rank)
    return sorted(scores.items(), key=lambda kv: kv[1], reverse=True)


def fetch_by_label(engine: Engine, label: str) -> list[Hit]:
    """Direct lookup: when we already KNOW the section we need (e.g. "POL-4"), don't search."""
    with Session(engine) as s:
        rows = s.scalars(select(KnowledgeChunk).where(KnowledgeChunk.label == label)
                         .order_by(KnowledgeChunk.chunk_id))
        return [Hit(r.chunk_id, r.doc_title, r.url, r.label, r.text, 1.0) for r in rows]


def _vector_ids(s: Session, qvec: list[float], k: int, exclude_doc: str | None) -> list[str]:
    stmt = select(KnowledgeChunk.chunk_id)
    if exclude_doc:
        stmt = stmt.where(KnowledgeChunk.doc_id != exclude_doc)
    stmt = stmt.order_by(KnowledgeChunk.embedding.cosine_distance(qvec)).limit(k)
    return list(s.scalars(stmt))


def _keyword_ids(s: Session, query: str, k: int, exclude_doc: str | None) -> list[str]:
    # plainto_tsquery joins words with AND (all must appear): too strict for messy complaints.
    # Swap AND (&) for OR (|) so any matching word counts; ts_rank_cd still prefers chunks
    # containing more of the words, close together.
    tsq = func.to_tsquery("english", func.replace(
        cast(func.plainto_tsquery("english", query), Text), "&", "|"))
    stmt = select(KnowledgeChunk.chunk_id).where(KnowledgeChunk.tsv.op("@@")(tsq))
    if exclude_doc:
        stmt = stmt.where(KnowledgeChunk.doc_id != exclude_doc)
    stmt = stmt.order_by(func.ts_rank_cd(KnowledgeChunk.tsv, tsq).desc()).limit(k)
    return list(s.scalars(stmt))


class Retriever:
    def __init__(self, engine: Engine, jina: JinaClient):
        self.engine, self.jina = engine, jina
        st = get_settings()
        self.top_k, self.top_n = st.retrieve_top_k, st.rerank_top_n
        self.keyword_weight = st.keyword_weight

    def search(self, query: str, mode: str = "hybrid+rerank",
               exclude_doc: str | None = None) -> SearchResult:
        """mode: 'vector', 'keyword', 'hybrid' or 'hybrid+rerank' (the others exist for evaluation).
        exclude_doc: leave one document out (metadata filter), e.g. the policy we fetch directly."""
        notes: list[str] = []
        degraded = False
        with Session(self.engine) as s:
            vec_ids: list[str] = []
            if mode != "keyword":
                try:
                    qvec = self.jina.embed([query], task="retrieval.query")[0]
                    vec_ids = _vector_ids(s, qvec, self.top_k, exclude_doc)
                except JinaError as exc:  # embeddings down: keyword search still answers
                    log.warning("embedding failed, keyword search only: %s", exc)
                    notes.append(f"vector search unavailable: {exc}")
                    degraded, mode = True, "keyword"
            kw_ids = _keyword_ids(s, query, self.top_k, exclude_doc) if mode != "vector" else []
            if mode == "vector":
                ranked = [(cid, 1.0 / (60 + i)) for i, cid in enumerate(vec_ids, 1)]
            elif mode == "keyword":
                ranked = [(cid, 1.0 / (60 + i)) for i, cid in enumerate(kw_ids, 1)]
            else:
                ranked = rrf([vec_ids, kw_ids], weights=[1.0, self.keyword_weight])[: self.top_k]
            rows = {r.chunk_id: r for r in s.scalars(
                select(KnowledgeChunk).where(KnowledgeChunk.chunk_id.in_([c for c, _ in ranked])))}

        candidates = [Hit(c, rows[c].doc_title, rows[c].url, rows[c].label, rows[c].text, score)
                      for c, score in ranked]
        if mode != "hybrid+rerank" or not candidates:
            return SearchResult(candidates[: self.top_n], mode, degraded, notes)

        try:
            hits = self.jina.rerank(query, [h.text for h in candidates], top_n=self.top_n)
        except JinaError as exc:   # graceful degradation: still answer, just less precisely
            log.warning("rerank failed, using hybrid order: %s", exc)
            notes.append(f"rerank unavailable: {exc}")
            return SearchResult(candidates[: self.top_n], "hybrid", degraded=True, notes=notes)
        reranked = []
        for h in hits:
            c = candidates[h.index]
            c.score = h.score
            reranked.append(c)
        return SearchResult(reranked, mode)


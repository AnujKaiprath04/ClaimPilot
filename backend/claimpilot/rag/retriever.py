"""Hybrid clause retrieval: vector search + keyword search, fused by rank.

Semantic search finds paraphrases ("attendant meals" -> food charges for
attendants); keyword search finds exact terms that embeddings blur ("ICU",
"Excl02", "hernia"). Reciprocal rank fusion combines the two lists using ranks
only, so the two scores never need calibrating against each other.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from claimpilot.rag.embed import Embedder
from claimpilot.rag.store import ClauseStore, InMemoryClauseStore
from claimpilot.rag.wording import Clause, Wording

RRF_K = 60
CANDIDATES = 20


class SearchMode(StrEnum):
    HYBRID = "hybrid"
    VECTOR = "vector"
    KEYWORD = "keyword"


@dataclass(frozen=True, slots=True)
class Hit:
    clause: Clause
    score: float
    vector_rank: int | None
    keyword_rank: int | None


def rrf(rankings: Sequence[Sequence[str]], k: int = RRF_K) -> list[tuple[str, float]]:
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, clause_id in enumerate(ranking, 1):
            scores[clause_id] = scores.get(clause_id, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))


@dataclass
class Retriever:
    store: ClauseStore
    embedder: Embedder

    def __post_init__(self) -> None:
        self._by_id = {c.clause_id: c for c in self.store.clauses()}

    @classmethod
    def in_memory(cls, wording: Wording, embedder: Embedder) -> Retriever:
        clauses = list(wording.clauses)
        vectors = embedder.embed([c.embedding_text() for c in clauses])
        return cls(InMemoryClauseStore(wording.product_code, clauses, vectors), embedder)

    def get(self, clause_id: str) -> Clause:
        return self._by_id[clause_id]

    def has(self, clause_id: str) -> bool:
        return clause_id in self._by_id

    def search(
        self,
        query: str,
        k: int = 5,
        *,
        sections: Sequence[str] | None = None,
        mode: SearchMode = SearchMode.HYBRID,
    ) -> list[Hit]:
        vec: list[str] = []
        kw: list[str] = []
        if mode is not SearchMode.KEYWORD:
            qv = self.embedder.embed([query])[0]
            vec = [cid for cid, _ in self.store.vector_search(qv, CANDIDATES, sections)]
        if mode is not SearchMode.VECTOR:
            kw = [cid for cid, _ in self.store.keyword_search(query, CANDIDATES, sections)]
        fused = rrf([r for r in (vec, kw) if r])
        return [
            Hit(
                self._by_id[cid],
                score,
                vec.index(cid) + 1 if cid in vec else None,
                kw.index(cid) + 1 if cid in kw else None,
            )
            for cid, score in fused[:k]
        ]

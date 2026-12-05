"""Clause stores: where clause text and vectors live, and the two raw searches.

`InMemoryClauseStore` (numpy cosine + BM25) needs nothing running and is used
in tests and the offline eval. `PgClauseStore` keeps clauses in the
`policy_clauses` table: pgvector cosine distance for semantic search and
Postgres full-text search (`tsvector`, English stemming) for keywords. With
under a hundred clauses per product an exact scan is faster than an ANN index.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

import numpy as np
from sqlalchemy import Engine, delete, select, text
from sqlalchemy.orm import Session

from claimpilot.db.models import PolicyClause
from claimpilot.rag.embed import Vector
from claimpilot.rag.wording import Clause

_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "their",
        "this",
        "to",
        "was",
        "were",
        "will",
        "with",
        "which",
        "what",
        "any",
        "all",
        "can",
        "does",
        "do",
    ]
)


def tokens(text_: str) -> list[str]:
    """Lower-case word tokens with a light plural/suffix strip, for BM25."""
    out = []
    for word in re.findall(r"[a-z0-9]+", text_.lower()):
        if word in _STOP:
            continue
        t = word
        if len(t) > 4:
            if t.endswith("ies"):
                t = t[:-3] + "y"
            elif t.endswith(("ses", "xes", "zes", "ches", "shes")):
                t = t[:-2]
            elif t.endswith("s") and not t.endswith("ss"):
                t = t[:-1]
        out.append(t)
    return out


class ClauseStore(Protocol):
    product_code: str

    def clauses(self) -> list[Clause]: ...

    def vector_search(
        self, query: Vector, k: int, sections: Sequence[str] | None = None
    ) -> list[tuple[str, float]]: ...

    def keyword_search(
        self, query: str, k: int, sections: Sequence[str] | None = None
    ) -> list[tuple[str, float]]: ...


@dataclass
class InMemoryClauseStore:
    product_code: str
    items: list[Clause]
    vectors: Vector
    k1: float = 1.5
    b: float = 0.75
    _tf: list[Counter[str]] = field(init=False)
    _df: Counter[str] = field(init=False)
    _avg_len: float = field(init=False)

    def __post_init__(self) -> None:
        docs = [tokens(c.embedding_text()) for c in self.items]
        self._tf = [Counter(d) for d in docs]
        self._df = Counter(t for d in docs for t in set(d))
        self._avg_len = sum(len(d) for d in docs) / max(len(docs), 1)

    def clauses(self) -> list[Clause]:
        return list(self.items)

    def _allowed(self, sections: Sequence[str] | None) -> list[int]:
        return [i for i, c in enumerate(self.items) if not sections or c.section_id in sections]

    def vector_search(
        self, query: Vector, k: int, sections: Sequence[str] | None = None
    ) -> list[tuple[str, float]]:
        idx = self._allowed(sections)
        scores = self.vectors[idx] @ query
        order = np.argsort(-scores)[:k]
        return [(self.items[idx[i]].clause_id, float(scores[i])) for i in order]

    def keyword_search(
        self, query: str, k: int, sections: Sequence[str] | None = None
    ) -> list[tuple[str, float]]:
        q = tokens(query)
        n = len(self.items)
        scored = []
        for i in self._allowed(sections):
            tf, length = self._tf[i], sum(self._tf[i].values())
            score = 0.0
            for t in q:
                if t not in tf:
                    continue
                idf = math.log(1 + (n - self._df[t] + 0.5) / (self._df[t] + 0.5))
                f = tf[t]
                score += (
                    idf
                    * f
                    * (self.k1 + 1)
                    / (f + self.k1 * (1 - self.b + self.b * length / self._avg_len))
                )
            if score > 0:
                scored.append((self.items[i].clause_id, score))
        return sorted(scored, key=lambda s: -s[1])[:k]


_KEYWORD_SQL = text("""
    SELECT clause_ref, ts_rank_cd(search_tsv, q) AS score
    FROM policy_clauses,
         CAST(replace(CAST(plainto_tsquery('english', :query) AS text), '&', '|') AS tsquery) AS q
    WHERE product_code = :product AND search_tsv @@ q
      AND (CAST(:sections AS text[]) IS NULL OR section_ref = ANY(CAST(:sections AS text[])))
    ORDER BY score DESC
    LIMIT :k
""")


@dataclass
class PgClauseStore:
    engine: Engine
    product_code: str
    embedding_model: str

    def save(self, clauses: Sequence[Clause], vectors: Vector) -> int:
        """Replace this product's clauses (and vectors) with the given ones."""
        with Session(self.engine) as s, s.begin():
            s.execute(delete(PolicyClause).where(PolicyClause.product_code == self.product_code))
            s.add_all(
                PolicyClause(
                    product_code=self.product_code,
                    clause_ref=c.clause_id,
                    position=i,
                    title=c.title,
                    section_path=f"{c.section_id} {c.section_title}",
                    section_ref=c.section_id,
                    parent_ref=c.parent_id,
                    text=c.text,
                    content_sha=c.sha256,
                    embedding=v.tolist(),
                    embedding_model=self.embedding_model,
                )
                for i, (c, v) in enumerate(zip(clauses, vectors, strict=True))
            )
        return len(clauses)

    def clauses(self) -> list[Clause]:
        with Session(self.engine) as s:
            rows = s.scalars(
                select(PolicyClause)
                .where(PolicyClause.product_code == self.product_code)
                .order_by(PolicyClause.position)
            )
            return [
                Clause(
                    r.clause_ref, r.title, r.text, r.section_ref, r.section_path.partition(" ")[2]
                )
                for r in rows
            ]

    def vector_search(
        self, query: Vector, k: int, sections: Sequence[str] | None = None
    ) -> list[tuple[str, float]]:
        distance = PolicyClause.embedding.cosine_distance(query.tolist())
        stmt = (
            select(PolicyClause.clause_ref, distance)
            .where(
                PolicyClause.product_code == self.product_code,
                PolicyClause.embedding_model == self.embedding_model,
            )
            .order_by(distance)
            .limit(k)
        )
        if sections:
            stmt = stmt.where(PolicyClause.section_ref.in_(sections))
        with Session(self.engine) as s:
            return [(ref, 1.0 - float(d)) for ref, d in s.execute(stmt)]

    def keyword_search(
        self, query: str, k: int, sections: Sequence[str] | None = None
    ) -> list[tuple[str, float]]:
        with Session(self.engine) as s:
            rows = s.execute(
                _KEYWORD_SQL,
                {
                    "query": query,
                    "product": self.product_code,
                    "sections": list(sections) if sections else None,
                    "k": k,
                },
            )
            return [(ref, float(score)) for ref, score in rows]

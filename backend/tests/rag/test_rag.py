from __future__ import annotations

import numpy as np
import pytest
from sqlalchemy import Engine

from claimgen.catalog import CLAUSES
from claimpilot.evaluation.policy import retrieval_benchmark
from claimpilot.rag.embed import default_embedder
from claimpilot.rag.retriever import Retriever, SearchMode, rrf
from claimpilot.rag.store import PgClauseStore, tokens
from claimpilot.rag.wording import Wording, cites, load_wording, parse_wording


@pytest.fixture(scope="module")
def wording() -> Wording:
    return load_wording()


@pytest.fixture(scope="module")
def retriever(wording: Wording) -> Retriever:
    return Retriever.in_memory(wording, default_embedder())


def test_wording_parses_into_clauses(wording: Wording) -> None:
    assert wording.product_code == "AROGYA_SANJEEVANI"
    assert len(wording.clauses) > 60
    room = wording.get("C1.i")
    assert "2% of the sum insured" in room.text and room.parent_id == "C1"
    assert room.section_id == "C" and room.section_title == "Benefits covered"
    assert wording.get("Excl02.ii").parent_id == "Excl02"
    assert all(len(c.text.split()) >= 5 for c in wording.clauses)


def test_every_generator_citation_exists_in_wording(wording: Wording) -> None:
    assert set(CLAUSES.values()) <= wording.ids()


def test_parse_errors() -> None:
    with pytest.raises(ValueError, match="product_code"):
        parse_wording("## C Cover\n### C1 Thing\nText.")
    with pytest.raises(ValueError, match="duplicate"):
        parse_wording("product_code: X\n## C Cover\n### C1 A\nx\n### C1 B\ny")
    with pytest.raises(ValueError, match="no text"):
        parse_wording("product_code: X\n## C Cover\n### C1 A\n### C2 B\ny")


def test_cites() -> None:
    assert cites("Excl02.i", "Excl02") and cites("G4", "G4")
    assert not cites("Excl021", "Excl02") and not cites("Excl02", "Excl02.i")


def test_tokens_and_rrf() -> None:
    assert tokens("The Charges for diapers, glasses and therapies") == [
        "charge",
        "diaper",
        "glass",
        "therapy",
    ]
    fused = rrf([["a", "b", "c"], ["b", "c", "a"]])
    assert [cid for cid, _ in fused][:1] == ["b"]


def test_embeddings_are_unit_vectors() -> None:
    e = default_embedder()
    v = e.embed(["room rent", "ICU"])
    assert v.shape == (2, e.dim)
    assert np.allclose(np.linalg.norm(v, axis=1), 1, atol=1e-4)
    assert e.embed([]).shape == (0, e.dim)


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("maximum room rent per day", "C1.i"),
        ("Attendant food charges", "Annexure-I.3"),
        ("Unilateral inguinal hernia", "Excl02.i"),
        ("Total knee replacement", "Excl02.ii"),
        ("co-payment", "G4"),
    ],
)
def test_hybrid_search_top_hit(retriever: Retriever, query: str, expected: str) -> None:
    assert retriever.search(query, 3)[0].clause.clause_id == expected


def test_section_filter(retriever: Retriever) -> None:
    hits = retriever.search("charges", 5, sections=["Annexure-I"])
    assert hits and all(h.clause.section_id == "Annexure-I" for h in hits)


def test_retrieval_benchmark_floor(retriever: Retriever) -> None:
    """Guards against regressions in chunking, embedding or fusion."""
    scores = retrieval_benchmark(retriever)
    assert scores[SearchMode.HYBRID]["recall_at_5"] >= 0.95
    assert scores[SearchMode.HYBRID]["recall_at_10"] == 1.0


@pytest.mark.db
def test_pg_store_matches_in_memory(
    migrated_engine: Engine, wording: Wording, retriever: Retriever
) -> None:
    embedder = default_embedder()
    store = PgClauseStore(migrated_engine, wording.product_code, embedder.name)
    vectors = embedder.embed([c.embedding_text() for c in wording.clauses])
    assert store.save(wording.clauses, vectors) == len(wording.clauses)
    assert store.save(wording.clauses, vectors) == len(wording.clauses), "re-ingest replaces"
    assert [c.clause_id for c in store.clauses()] == [c.clause_id for c in wording.clauses]
    pg = Retriever(store, embedder)
    for q in ("maximum room rent per day", "Gloves (pairs)", "Total knee replacement"):
        assert pg.search(q, 1)[0].clause.clause_id == retriever.search(q, 1)[0].clause.clause_id
    assert store.keyword_search("diapers", 3, ["Annexure-I"])[0][0] == "Annexure-I.4"
    assert store.vector_search(vectors[0], 1)[0][0] == wording.clauses[0].clause_id

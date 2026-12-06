"""Recuperación documental (BM25 en español) con identificadores citables."""

from __future__ import annotations

from app.rag.retriever import stem, tokenize


def test_tokenize_normalizes_accents_and_stopwords():
    toks = tokenize("¿Qué hacer ante una AVERÍA de la catenaria?")
    assert "que" not in toks and "de" not in toks
    assert stem("averias") == stem("averia")


def test_search_returns_citable_chunks(retriever):
    res = retriever.search("arrollamiento de una persona en la vía", k=3)
    assert res
    top = res[0]
    assert top["doc"].startswith("04_") and "#" in top["id"]
    assert retriever.get(top["id"])["text"] == top["text"]


def test_search_compensation_rights(retriever):
    res = retriever.search("indemnización por retraso de 90 minutos derechos del viajero", k=3)
    assert any(r["doc"].startswith("06_") for r in res)


def test_search_irrelevant_query_returns_nothing(retriever):
    assert retriever.search("receta de paella valenciana con marisco") == []


def test_documents_listing(retriever):
    docs = retriever.documents()
    assert len(docs) >= 9 and all(d["sections"] for d in docs)

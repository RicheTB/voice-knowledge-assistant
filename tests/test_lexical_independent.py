"""Actual installed jieba; no model, database or Redis transport."""

import re
from concurrent.futures import ThreadPoolExecutor

import jieba
import pytest
from vka_core import lexical as lex


def test_real_dictionary_initialization_avoids_global_tokenizer_and_disk_cache(monkeypatch):
    monkeypatch.setattr(lex, "_TOKENIZER", None)

    def forbidden(*args, **kwargs):
        pytest.fail("jieba attempted global tokenizer/disk-cache initialization")

    monkeypatch.setattr(jieba.dt, "cut_for_search", forbidden)
    monkeypatch.setattr(jieba.Tokenizer, "initialize", forbidden)
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lex.document_terms, ["数据库不可删除 PostgreSQL 2026"] * 8))
    assert len(set(results)) == 1 and results[0]
    assert lex._TOKENIZER is not jieba.dt


@pytest.mark.parametrize(
    "text",
    [
        "不允许删除数据库",
        "x');DROP TABLE t;--",
        "&& | ! :* ( )",
        "ABC123 中文数据库",
        "é\r\nStraße",
        "a" * 256,
    ],
)
def test_terms_are_safe_and_query_lexemes_equal_document_unique_lexemes(text):
    document = lex.document_terms(text).split()
    query = lex.query_terms(text).split(" | ") if lex.query_terms(text) else []
    assert query == list(dict.fromkeys(document))
    assert all(re.fullmatch(r"[xh][0-9a-f]+", term) and len(term) <= 241 for term in document)


def test_normalization_negation_and_long_term_do_not_silently_disappear():
    assert lex.document_terms("É\r\nABC") == lex.document_terms("E\u0301\nabc")
    assert "不" in lex.tokens("不允许删除")
    term = lex.document_terms("a" * 256)
    assert term.startswith("h") and len(term) == 65
    assert term != lex.document_terms("a" * 255 + "b")


def test_rrf_hand_computed_union_ties_and_empty():
    a, b, c = (x * 64 for x in "abc")
    dense = [{"chunk_id": a, "score": -0.9}, {"chunk_id": b, "score": -1}]
    fts = [{"chunk_id": b, "score": 100}, {"chunk_id": c, "score": 0.1}]
    assert lex.reciprocal_rank_fusion(dense, fts, 3) == [
        {"chunk_id": b, "score": 1 / 62 + 1 / 61},
        {"chunk_id": a, "score": 1 / 61},
        {"chunk_id": c, "score": 1 / 62},
    ]
    assert lex.reciprocal_rank_fusion([dense[0]], [fts[0]], 2)[0]["chunk_id"] == a
    assert lex.reciprocal_rank_fusion([], [], 1) == []
    with pytest.raises(ValueError):
        lex.reciprocal_rank_fusion([dense[0], dense[0]], [], 2)

from pathlib import Path
from unittest.mock import Mock

import pytest
from vka_core.embedding_eval import PROFILE
from vka_core.lexical import LEXICAL_PROFILE, tokens
from vka_core.local_search import SearchError, SearchService, _entity_mentioned
from vka_core.rerank import explain, rerank

A, B = "a" * 64, "b" * 64


def row(key, text):
    return dict(
        chunk_id=key,
        source_id="src",
        version_sha256="c" * 64,
        chunker="span",
        ordinal=0,
        start=0,
        end=len(text),
        text=text,
    )


def test_exact_declared_entity_requires_boundaries():
    item = row(A, "【关系：甲公司｜运营｜Beta】")
    for query, expected in [
        ("关于甲公司的情况", True),
        ("Beta如何", True),
        ("乙甲公司", False),
        ("Beta2", False),
        ("？", False),
    ]:
        features = explain(query, set(tokens(query)), item, 2 / 61, 0.8, _entity_mentioned)
        assert features.exact_entity is expected
        assert features.fusion == 1 and features.semantic == 0.8
        assert 0 <= features.coverage <= 1


def test_semantic_ties_and_lexical_only():
    fused = [dict(chunk_id=key, score=1 / 61) for key in (A, B)]
    rows = [row(key, "资料") for key in (A, B)]
    assert rerank("资料", fused, [], rows, _entity_mentioned) == fused
    dense = [dict(chunk_id=B, score=0.8)]
    assert rerank("资料", fused, dense, rows, _entity_mentioned) == fused[::-1]


@pytest.mark.parametrize("changed", [True, False])
def test_hybrid_before_k_and_final_snapshot(changed):
    repo, cache = Mock(), Mock()
    repo.status.return_value = dict(
        active_generation_id="g",
        profile_id=PROFILE,
        lexical_profile_id=LEXICAL_PROFILE,
        index_revision=1,
        data_revision=1,
    )
    repo.acquire.return_value = dict(
        generation_id="g",
        profile_id=PROFILE,
        index_revision=1,
        data_revision=1,
        lease_token="lease",
    )
    repo.search_leased.return_value = [dict(chunk_id=A, score=0.9), dict(chunk_id=B, score=0.88)]
    repo.lexical_leased.return_value = [dict(chunk_id=A, score=0.4), dict(chunk_id=B, score=0.1)]
    target = row(B, "Alpha Beta")
    repo.resolve_current_snapshot.side_effect = [
        [row(A, "Alpha Alpha"), target],
        [] if changed else [target],
    ]
    cache.get.return_value = None
    service = SearchService(
        repo, Path("."), Path("."), mode="hybrid", encoder=lambda *a, **kw: [[1.0]], cache=cache
    )
    if changed:
        with pytest.raises(SearchError, match="snapshot_changed"):
            service.search("o", "t", "Alpha Beta", 1)
        cache.put.assert_not_called()
    else:
        result = service.search("o", "t", "Alpha Beta", 1)
        assert result["evidence"] == [{**target, "score": 2 / 62, "pdf_page_map": None}]
        assert cache.put.call_args.args[1] == [dict(chunk_id=B, score=2 / 62)]
        assert "rerank" in cache.key.call_args.args[0]["strategy"]
    repo.release.assert_called_once()


@pytest.mark.parametrize("review", [True, False])
def test_desktop_hybrid_settings(monkeypatch, review):
    import runpy

    settings = runpy.run_path(str(Path(__file__).parents[1] / "scripts/local_mvp.py"))[
        "settings_env"
    ]
    monkeypatch.setitem(settings.__globals__, "read_private", lambda *_: b"a" * 40)
    monkeypatch.setitem(
        settings.__globals__,
        "read_json",
        lambda *_: {"model_id": "deepseek-flash", "api_key": None},
    )
    config = dict(
        api_port=54321,
        web_dist="/unused/dist",
        model_root="/unused/model",
        assets="/unused/assets.json",
    )
    env, _ = settings(Path("/unused"), config, review)
    assert env["VKA_SEARCH_RETRIEVAL_MODE"] == "hybrid"
    assert env["VKA_SEARCH_CACHE_ENABLED"] == "true"

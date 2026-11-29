import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
from vka_core.embedding_eval import PROFILE
from vka_core.index_lifecycle import IndexSnapshotChanged, RelationIndexNotReady
from vka_core.local_encoding import EncodingError
from vka_core.local_search import SearchError, SearchService, normalize_query
from vka_core.vector_store import VectorError


@pytest.fixture
def setup():
    repo = Mock()
    lease = dict(
        generation_id=str(uuid4()),
        profile_id=PROFILE,
        index_revision=1,
        data_revision=1,
        lease_token=str(uuid4()),
    )
    row = dict(
        chunk_id="a" * 64,
        source_id="a",
        version_sha256="b" * 64,
        chunker="span-v1",
        ordinal=0,
        start=0,
        end=2,
        text="证据",
        private="secret",
    )
    repo.status.return_value = dict(active_generation_id=lease["generation_id"], profile_id=PROFILE)
    repo.acquire.return_value = lease
    repo.search_leased.return_value = [{**row, "score": 0.9}]
    repo.resolve_current_snapshot.return_value = [row]
    encoder = Mock(return_value=[[1.0] + [0.0] * 1023])
    service = SearchService(repo, Path("/model"), Path("/assets.json"), encoder=encoder)
    return service, repo, encoder, lease


@pytest.mark.parametrize(
    "query", [None, True, 5, [], {}, "", " \r\n", "a" * 257, "a" * 4097, "\0", "\ud800", "\udfff"]
)
def test_invalid_query_is_rejected_before_resources(setup, query):
    service, repo, encoder, _ = setup
    with pytest.raises(SearchError, match="invalid_request"):
        service.search("owner", "topic", query)
    assert not repo.mock_calls and not encoder.mock_calls


@pytest.mark.parametrize("k", [True, 0, 11, 1.5, "2", None])
def test_invalid_k_never_connects(setup, k):
    service, repo, _, _ = setup
    with pytest.raises(SearchError, match="invalid_request"):
        service.search("owner", "topic", "问题", k)
    assert not repo.mock_calls


def test_normalization_exactness():
    assert normalize_query("  e\u0301\r\n中\r文 \n") == "é\n中\n文"
    assert normalize_query("中" * 256) == "中" * 256
    assert normalize_query(" " * 4095 + "a") == "a"


def test_encoding_without_reader_or_sql_transaction_and_final_projection(setup):
    service, repo, encoder, lease = setup

    def encode(texts, *_args, **kwargs):
        repo.acquire.assert_not_called()
        repo.search_leased.assert_not_called()
        assert texts == ["é\n问题"]
        assert kwargs["wall_seconds"] == 30 and kwargs["heartbeat"]()
        return [[1.0] + [0.0] * 1023]

    encoder.side_effect = encode
    result = service.search("owner", "topic", " e\u0301\r\n问题 ")
    assert result["snapshot"] == {k: v for k, v in lease.items() if k != "lease_token"}
    assert result["evidence"][0]["text"] == "证据"
    assert "private" not in result["evidence"][0]
    assert "query" not in result and "lease_token" not in str(result)
    repo.release.assert_called_once_with("owner", "topic", lease["lease_token"])


@pytest.mark.parametrize(
    "state,code",
    [
        ({"active_generation_id": None}, "index_not_ready"),
        ({"active_generation_id": "present", "profile_id": "other"}, "profile_mismatch"),
    ],
)
def test_unusable_index_never_loads_model(setup, state, code):
    service, repo, encoder, _ = setup
    repo.status.return_value = state
    with pytest.raises(SearchError, match=code):
        service.search("owner", "topic", "问题")
    encoder.assert_not_called()
    repo.acquire.assert_not_called()


@pytest.mark.parametrize(
    "stage,error,code,release",
    [
        ("status", VectorError("secret"), "retrieval_unavailable", False),
        ("acquire", VectorError("secret"), "retrieval_unavailable", False),
        ("search_leased", VectorError("secret"), "retrieval_unavailable", True),
        ("resolve_current_snapshot", IndexSnapshotChanged("secret"), "snapshot_changed", True),
        ("release", VectorError("secret"), "retrieval_unavailable", True),
    ],
)
def test_storage_failures_release_capacity_without_false_success(
    setup, stage, error, code, release
):
    service, repo, _, _ = setup
    getattr(repo, stage).side_effect = error
    with pytest.raises(SearchError) as caught:
        service.search("owner", "topic", "问题")
    assert str(caught.value) == code
    assert repo.release.called == release
    getattr(repo, stage).side_effect = None
    assert service.search("owner", "topic", "重试")["evidence"]


def test_encoder_failure_has_no_lease_and_slot_can_be_reused(setup):
    service, repo, encoder, _ = setup
    encoder.side_effect = EncodingError("resource_limit")
    with pytest.raises(SearchError, match="encoding_unavailable"):
        service.search("owner", "topic", "问题")
    repo.acquire.assert_not_called()
    repo.release.assert_not_called()
    encoder.side_effect = None
    assert service.search("owner", "topic", "重试")["evidence"]


def test_only_one_full_operation_while_model_or_release_is_running(setup):
    service, repo, encoder, _ = setup
    entered, proceed = threading.Event(), threading.Event()

    def release(*args):
        entered.set()
        assert proceed.wait(3)

    repo.release.side_effect = release
    with ThreadPoolExecutor(max_workers=1) as pool:
        work = pool.submit(service.search, "owner", "topic", "问题")
        try:
            assert entered.wait(3)
            with pytest.raises(SearchError, match="search_busy"):
                service.search("owner", "topic", "并发问题")
            assert encoder.call_count == 1
        finally:
            proceed.set()
        assert work.result(timeout=3)["evidence"]


def test_close_signals_encoder_and_rejects_new_operations(setup):
    service, repo, encoder, _ = setup

    def encode(*args, **kwargs):
        service.close()
        assert kwargs["stop"].is_set() and not kwargs["heartbeat"]()
        return [[1.0] + [0.0] * 1023]

    encoder.side_effect = encode
    with pytest.raises(SearchError, match="retrieval_unavailable"):
        service.search("owner", "topic", "问题")
    repo.acquire.assert_not_called()
    with pytest.raises(SearchError, match="retrieval_unavailable"):
        service.search("owner", "topic", "新问题")
    assert encoder.call_count == 1


@pytest.mark.parametrize("score", [float("nan"), float("inf"), -2, 2, True, "0.9"])
def test_corrupt_scores_fail_closed_and_release(setup, score):
    service, repo, _, _ = setup
    repo.search_leased.return_value[0]["score"] = score
    with pytest.raises(SearchError, match="retrieval_unavailable"):
        service.search("owner", "topic", "问题")
    repo.release.assert_called_once()


def test_empty_and_disappearing_candidates_are_distinct(setup):
    service, repo, _, _ = setup
    repo.resolve_current_snapshot.return_value = []
    with pytest.raises(SearchError, match="snapshot_changed"):
        service.search("owner", "topic", "问题")
    repo.search_leased.return_value = []
    assert service.search("owner", "topic", "问题")["evidence"] == []
    assert repo.resolve_current_snapshot.call_count == 2


def expected(lease):
    return {k: lease[k] for k in ("generation_id", "index_revision", "data_revision")}


def test_resolve_missing_evidence_never_encodes(setup):
    service, repo, encoder, lease = setup
    result = service.resolve("owner", "topic", expected(lease), ["a" * 64, "c" * 64])
    assert result["missing_chunk_ids"] == ["c" * 64]
    assert "score" not in result["evidence"][0]
    encoder.assert_not_called()
    repo.release.assert_called_once()


@pytest.mark.parametrize(
    "key,value", [("generation_id", str(uuid4())), ("index_revision", 2), ("data_revision", 2)]
)
def test_resolve_version_mismatch_releases_without_reading_body(setup, key, value):
    service, repo, _, lease = setup
    snapshot = {**expected(lease), key: value}
    with pytest.raises(SearchError, match="snapshot_changed"):
        service.resolve("owner", "topic", snapshot, ["a" * 64])
    repo.resolve_current_snapshot.assert_not_called()
    repo.release.assert_called_once()


@pytest.mark.parametrize("ids", [[], ["a" * 64] * 2, ["b" * 63], ["A" * 64], [True], "a"])
def test_resolve_bad_ids_never_connects(setup, ids):
    service, repo, _, lease = setup
    with pytest.raises(SearchError, match="invalid_request"):
        service.resolve("owner", "topic", expected(lease), ids)
    assert not repo.mock_calls


@pytest.mark.parametrize(
    "key,value",
    [
        ("generation_id", "bad"),
        ("index_revision", True),
        ("data_revision", -1),
        ("data_revision", 2**63),
        ("profile_id", PROFILE),
    ],
)
def test_resolve_bad_snapshot_never_connects(setup, key, value):
    service, repo, _, lease = setup
    with pytest.raises(SearchError, match="invalid_request"):
        service.resolve("owner", "topic", {**expected(lease), key: value}, ["a" * 64])
    assert not repo.mock_calls


def test_topic_evidence_uses_current_lease_without_query_model_or_lexical_index(setup):
    service, repo, encoder, lease = setup
    service.mode = "hybrid"
    repo.read_topic_relation_rows.return_value = repo.resolve_current_snapshot.return_value
    view = service.read_topic_evidence("owner", "topic")
    assert view["snapshot"]["generation_id"] == lease["generation_id"]
    assert "private" not in view["evidence"][0]
    repo.status.assert_called_once_with("owner", "topic")
    repo.release.assert_called_once_with("owner", "topic", lease["lease_token"])
    encoder.assert_not_called()


def test_scope_overflow_releases_lease_and_allows_followup(setup):
    from vka_core.index_lifecycle import RelationScopeLimit

    service, repo, encoder, lease = setup
    repo.read_topic_relation_rows.side_effect = [RelationScopeLimit(), []]
    with pytest.raises(SearchError, match="relation_scope_limit"):
        service.read_topic_evidence("owner", "topic")
    assert service.read_topic_evidence("owner", "topic")["evidence"] == []
    assert repo.release.call_count == 2 and not encoder.called


def test_entity_exploration_reads_persisted_facts_and_returns_only_used_citations(setup):
    service, repo, encoder, lease = setup
    first = {
        "subject": "甲",
        "predicate": "连接",
        "object": "乙",
        "chunk_id": "a" * 64,
        "source_id": "first",
        "version_sha256": "b" * 64,
        "start": 0,
        "end": 12,
        "quote": "【关系：甲｜连接｜乙】",
        "evidence_chunker": "span-v1",
        "evidence_ordinal": 0,
        "evidence_start": 0,
        "evidence_end": 12,
        "evidence_text": "【关系：甲｜连接｜乙】",
    }
    second = {
        **first,
        "subject": "乙",
        "predicate": "属于",
        "object": "丙",
        "chunk_id": "c" * 64,
        "source_id": "second",
        "start": 20,
        "end": 32,
        "quote": "【关系：乙｜属于｜丙】",
        "evidence_start": 0,
        "evidence_end": 12,
        "evidence_text": "【关系：乙｜属于｜丙】",
    }
    repo.read_entity_relation_rows.return_value = [first, second]
    result = service.explore_entity("owner", "topic", "甲", "outgoing")
    assert result["snapshot"]["generation_id"] == lease["generation_id"]
    assert [(edge["subject"], edge["object"]) for edge in result["edges"]] == [
        ("甲", "乙"),
        ("乙", "丙"),
    ]
    assert result["paths"] == [[0, 1]]
    assert {item["chunk_id"] for item in result["evidence"]} == {"a" * 64, "c" * 64}
    repo.read_entity_relation_rows.assert_called_once_with(
        "owner", "topic", lease["lease_token"], PROFILE, "甲", "outgoing"
    )
    assert repo.release.call_count == 1
    encoder.assert_not_called()


def test_answer_search_adds_only_a_query_named_two_hop_relation_path(setup):
    service, repo, _encoder, lease = setup
    first_quote = "【关系：甲｜连接｜乙】"
    first_text = f"记录：{first_quote}"
    second_quote = "【关系：乙｜属于｜丙】"
    second_text = f"资料：{second_quote}"
    base = {
        "chunk_id": "a" * 64,
        "source_id": "first",
        "version_sha256": "b" * 64,
        "chunker": "span-v1",
        "ordinal": 0,
        "start": 0,
        "end": len(first_text),
        "text": first_text,
    }
    first = {
        "subject": "甲",
        "predicate": "连接",
        "object": "乙",
        "chunk_id": base["chunk_id"],
        "source_id": "first",
        "version_sha256": base["version_sha256"],
        "start": first_text.index(first_quote),
        "end": first_text.index(first_quote) + len(first_quote),
        "quote": first_quote,
        "evidence_chunker": "span-v1",
        "evidence_ordinal": 0,
        "evidence_start": 0,
        "evidence_end": len(first_text),
        "evidence_text": first_text,
    }
    second_start = second_text.index(second_quote)
    second = {
        **first,
        "subject": "乙",
        "predicate": "属于",
        "object": "丙",
        "chunk_id": "c" * 64,
        "source_id": "second",
        "version_sha256": "d" * 64,
        "start": second_start,
        "end": second_start + len(second_quote),
        "quote": second_quote,
        "evidence_end": len(second_text),
        "evidence_text": second_text,
    }
    distractors = [
        {
            **base,
            "chunk_id": f"{index + 1:064x}",
            "source_id": f"neutral-{index}",
            "text": "无关资料",
            "end": len("无关资料"),
        }
        for index in range(4)
    ]
    repo.search_leased.return_value = [
        *[{**item, "score": 0.2} for item in distractors],
        {**base, "score": 0.9},
    ]
    repo.resolve_current_snapshot.return_value = [*distractors, base]
    repo.read_entity_relation_rows.side_effect = [[first, second], []]

    result = service.search_for_answer("owner", "topic", "甲如何连接到丙？")

    assert [row["source_id"] for row in result["evidence"][:2]] == ["first", "second"]
    assert result["_relation_context_limited"] is False
    assert repo.read_entity_relation_rows.call_count == 2
    assert repo.release.call_count == 2
    assert result["snapshot"]["generation_id"] == lease["generation_id"]


def test_answer_search_keeps_two_hop_path_together_ahead_of_direct_edges(setup):
    service, repo, _encoder, _lease = setup

    def fact(subject, predicate, target, chunk_id, source_id):
        quote = f"【关系：{subject}｜{predicate}｜{target}】"
        text = f"资料：{quote}"
        start = text.index(quote)
        return {
            "subject": subject,
            "predicate": predicate,
            "object": target,
            "chunk_id": chunk_id,
            "source_id": source_id,
            "version_sha256": "b" * 64,
            "start": start,
            "end": start + len(quote),
            "quote": quote,
            "evidence_chunker": "span-v1",
            "evidence_ordinal": 0,
            "evidence_start": 0,
            "evidence_end": len(text),
            "evidence_text": text,
        }

    facts = [
        fact("甲", "连接", entity, f"{index + 1:064x}", f"direct-{index}")
        for index, entity in enumerate(("乙", "丙", "丁", "戊", "己", "庚"))
    ]
    facts.append(fact("乙", "连接", "辛", "f" * 64, "path-end"))
    anchor = facts[0]
    distractors = [
        {
            "chunk_id": f"{index + 16:064x}",
            "source_id": f"neutral-{index}",
            "version_sha256": "c" * 64,
            "chunker": "span-v1",
            "ordinal": 0,
            "start": 0,
            "end": len("无关资料"),
            "text": "无关资料",
        }
        for index in range(2)
    ]
    anchor_text = anchor["evidence_text"]
    anchor_row = {
        "chunk_id": anchor["chunk_id"],
        "source_id": anchor["source_id"],
        "version_sha256": anchor["version_sha256"],
        "chunker": "span-v1",
        "ordinal": 0,
        "start": anchor["evidence_start"],
        "end": anchor["evidence_end"],
        "text": anchor_text,
    }
    repo.search_leased.return_value = [
        *[{**row, "score": 0.2} for row in distractors],
        {**anchor_row, "score": 0.9},
    ]
    repo.resolve_current_snapshot.return_value = [*distractors, anchor_row]
    repo.read_entity_relation_rows.side_effect = [facts, []]

    result = service.search_for_answer("owner", "topic", "甲如何连接乙、丙、丁、戊、己、庚、辛？")

    assert [row["source_id"] for row in result["evidence"][:2]] == ["direct-0", "path-end"]
    assert len(result["evidence"][:5]) == 5
    assert result["_relation_context_limited"] is True


def test_answer_search_skips_two_hop_path_atomically_when_only_one_slot_remains(setup):
    service, repo, _encoder, _lease = setup

    def fact(subject, target, chunk_id, source_id):
        quote = f"【关系：{subject}｜连接｜{target}】"
        text = f"资料：{quote}"
        start = text.index(quote)
        return {
            "subject": subject,
            "predicate": "连接",
            "object": target,
            "chunk_id": chunk_id,
            "source_id": source_id,
            "version_sha256": "b" * 64,
            "start": start,
            "end": start + len(quote),
            "quote": quote,
            "evidence_chunker": "span-v1",
            "evidence_ordinal": 0,
            "evidence_start": 0,
            "evidence_end": len(text),
            "evidence_text": text,
        }

    facts = [
        fact("甲", entity, f"{index + 1:064x}", f"path-{index + 1}-first")
        for index, entity in enumerate(("乙", "丙", "丁"))
    ]
    facts.extend(
        (
            fact("乙", "戊", "4" * 64, "path-1-last"),
            fact("丙", "己", "5" * 64, "path-2-last"),
            fact("丁", "庚", "6" * 64, "path-3-last"),
        )
    )
    anchor = facts[0]
    distractors = [
        {
            "chunk_id": f"{index + 16:064x}",
            "source_id": f"neutral-{index}",
            "version_sha256": "c" * 64,
            "chunker": "span-v1",
            "ordinal": 0,
            "start": 0,
            "end": len("无关资料"),
            "text": "无关资料",
        }
        for index in range(4)
    ]
    anchor_row = {
        "chunk_id": anchor["chunk_id"],
        "source_id": anchor["source_id"],
        "version_sha256": anchor["version_sha256"],
        "chunker": "span-v1",
        "ordinal": 0,
        "start": anchor["evidence_start"],
        "end": anchor["evidence_end"],
        "text": anchor["evidence_text"],
    }
    repo.search_leased.return_value = [
        *[{**row, "score": 0.2} for row in distractors],
        {**anchor_row, "score": 0.9},
    ]
    repo.resolve_current_snapshot.return_value = [*distractors, anchor_row]
    repo.read_entity_relation_rows.side_effect = [facts, []]

    result = service.search_for_answer("owner", "topic", "甲如何连接到戊、己、庚？")
    selected = {row["chunk_id"] for row in result["evidence"][:5]}

    assert {
        facts[0]["chunk_id"],
        facts[3]["chunk_id"],
        facts[1]["chunk_id"],
        facts[4]["chunk_id"],
    } <= selected
    assert facts[2]["chunk_id"] not in selected
    assert facts[5]["chunk_id"] not in selected
    assert len(selected) == 5
    assert result["_relation_context_limited"] is True


def test_answer_search_does_not_match_entity_inside_compound_word(setup):
    service, repo, _encoder, _lease = setup
    quote = "【关系：猫｜连接｜乙】"
    text = f"记录：{quote}"
    base = {
        "chunk_id": "a" * 64,
        "source_id": "base",
        "version_sha256": "b" * 64,
        "chunker": "span-v1",
        "ordinal": 0,
        "start": 0,
        "end": len(text),
        "text": text,
    }
    related_quote = "【关系：猫｜关联｜乙】"
    related_text = f"另一来源：{related_quote}"
    start = related_text.index(related_quote)
    fact = {
        "subject": "猫",
        "predicate": "关联",
        "object": "乙",
        "chunk_id": "c" * 64,
        "source_id": "related",
        "version_sha256": "d" * 64,
        "start": start,
        "end": start + len(related_quote),
        "quote": related_quote,
        "evidence_chunker": "span-v1",
        "evidence_ordinal": 0,
        "evidence_start": 0,
        "evidence_end": len(related_text),
        "evidence_text": related_text,
    }
    repo.search_leased.return_value = [{**base, "score": 0.9}]
    repo.resolve_current_snapshot.return_value = [base]

    def read_relations(_owner, _topic, _token, _profile, entity, direction):
        if entity == "猫" and direction == "outgoing":
            return [fact]
        return []

    repo.read_entity_relation_rows.side_effect = read_relations
    result = service.search_for_answer("owner", "topic", "猫眼电影如何连接到乙？")

    assert [row["chunk_id"] for row in result["evidence"]] == [base["chunk_id"]]
    assert all(call.args[4] != "猫" for call in repo.read_entity_relation_rows.call_args_list)


def test_answer_search_does_not_add_a_path_with_an_unmentioned_endpoint(setup):
    service, repo, _encoder, _lease = setup
    quote = "【关系：甲｜连接｜乙】"
    text = f"记录：{quote}"
    base = {
        "chunk_id": "a" * 64,
        "source_id": "first",
        "version_sha256": "b" * 64,
        "chunker": "span-v1",
        "ordinal": 0,
        "start": 0,
        "end": len(text),
        "text": text,
    }
    first = {
        "subject": "甲",
        "predicate": "连接",
        "object": "乙",
        "chunk_id": base["chunk_id"],
        "source_id": "first",
        "version_sha256": base["version_sha256"],
        "start": 3,
        "end": 3 + len(quote),
        "quote": quote,
        "evidence_chunker": "span-v1",
        "evidence_ordinal": 0,
        "evidence_start": 0,
        "evidence_end": len(text),
        "evidence_text": text,
    }
    repo.search_leased.return_value = [{**base, "score": 0.9}]
    repo.resolve_current_snapshot.return_value = [base]
    repo.read_entity_relation_rows.side_effect = [[first], []]

    result = service.search_for_answer("owner", "topic", "甲和陌生人有什么关系？")

    assert [row["source_id"] for row in result["evidence"]] == ["first"]
    assert "_relation_context_limited" not in result


def test_answer_search_rejects_relation_evidence_from_a_changed_snapshot(setup):
    service, repo, _encoder, lease = setup
    quote = "【关系：甲｜连接｜乙】"
    row = {
        "chunk_id": "a" * 64,
        "source_id": "first",
        "version_sha256": "b" * 64,
        "chunker": "span-v1",
        "ordinal": 0,
        "start": 0,
        "end": len(quote),
        "text": quote,
    }
    repo.search_leased.return_value = [{**row, "score": 0.9}]
    repo.resolve_current_snapshot.return_value = [row]
    repo.acquire.side_effect = [lease, {**lease, "data_revision": 2}]

    with pytest.raises(SearchError, match="snapshot_changed"):
        service.search_for_answer("owner", "topic", "甲如何连接到乙？")

    assert repo.release.call_count == 2


def test_answer_search_rejects_graph_quote_that_does_not_match_current_chunk(setup):
    service, repo, _encoder, _lease = setup
    quote = "【关系：甲｜连接｜乙】"
    row = {
        "chunk_id": "a" * 64,
        "source_id": "first",
        "version_sha256": "b" * 64,
        "chunker": "span-v1",
        "ordinal": 0,
        "start": 0,
        "end": len(quote),
        "text": quote,
    }
    fact = {
        "subject": "甲",
        "predicate": "连接",
        "object": "乙",
        "chunk_id": row["chunk_id"],
        "source_id": "first",
        "version_sha256": row["version_sha256"],
        "start": 0,
        "end": len(quote),
        "quote": quote,
        "evidence_chunker": "span-v1",
        "evidence_ordinal": 0,
        "evidence_start": 0,
        "evidence_end": len(quote),
        "evidence_text": "【关系：甲｜连接｜旧】",
    }
    repo.search_leased.return_value = [{**row, "score": 0.9}]
    repo.resolve_current_snapshot.return_value = [row]
    repo.read_entity_relation_rows.side_effect = [[fact], []]

    with pytest.raises(SearchError, match="retrieval_unavailable"):
        service.search_for_answer("owner", "topic", "甲如何连接到乙？")

    assert repo.release.call_count == 2


def test_unmaterialized_relation_generation_fails_closed_and_releases_lease(setup):
    service, repo, encoder, lease = setup
    repo.read_entity_relation_rows.side_effect = [RelationIndexNotReady(), []]
    with pytest.raises(SearchError, match="relation_index_not_ready"):
        service.explore_entity("owner", "topic", "甲", "outgoing")
    result = service.explore_entity("owner", "topic", "甲", "outgoing")
    assert result["edges"] == result["paths"] == result["evidence"] == []
    assert repo.release.call_count == 2
    encoder.assert_not_called()

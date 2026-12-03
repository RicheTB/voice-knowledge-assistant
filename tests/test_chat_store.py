"""Offline store boundary/transaction checks; real SQL cases live in integration."""

import json
from contextlib import nullcontext
from datetime import datetime, timezone
from unittest.mock import Mock
from uuid import uuid4

import psycopg
import pytest
from vka_core import chat_store
from vka_core.chat_store import ChatError, ChatRepository

DSN = "host=/unused dbname=chat_store_offline user=test"
CONVERSATION = str(uuid4())
RESPONSE = str(uuid4())
TOKEN = str(uuid4())
SNAPSHOT = {"generation_id": str(uuid4()), "data_revision": 1, "index_revision": 2}
PARTIAL_CITATION = {
    "chunk_id": "a" * 64,
    "source_id": "synthetic-source",
    "version_sha256": "b" * 64,
    "quote": "项目资料",
    "start": 12,
    "end": 16,
}


def result(snapshot=None, revision=0, **changes):
    return {
        "status": "insufficient_evidence" if snapshot is None else "answered",
        "answer": "合成回答",
        "citations": [],
        "snapshot": snapshot,
        "context_revision": revision,
        "context_limited": False,
        "usage": {"input_tokens": 0, "output_tokens": 0},
        "model_id": None,
        **changes,
    }


@pytest.fixture
def repo(monkeypatch):
    connection = Mock(side_effect=AssertionError("invalid input reached the database"))
    monkeypatch.setattr("vka_core.queue.psycopg.connect", connection)
    return ChatRepository(DSN)


@pytest.mark.parametrize("dsn", [None, "", "dbname=test", "host=localhost dbname=x", "invalid"])
def test_explicit_connection_only(dsn):
    with pytest.raises(ChatError, match="^invalid_request$"):
        ChatRepository(dsn)


@pytest.mark.parametrize("question", [None, "", " \r\n ", "x\0y", "\ud800", "a" * 2001])
def test_question_rejected_before_db(repo, question):
    with pytest.raises(ChatError, match="^invalid_request$"):
        repo.begin("owner", "topic", CONVERSATION, "key", question, str(uuid4()))


def test_normalization_and_question_bounds():
    assert chat_store._text("  e\u0301\r\nx\ry  ") == "é\nx\ny"
    assert chat_store._text("中" * 2000) == "中" * 2000
    assert chat_store._text("😀" * 2000) == "😀" * 2000
    with pytest.raises(ChatError):
        chat_store._text("a" * 9, 10, 8)


@pytest.mark.parametrize("control", ["\x01", "\x7f", "\u200b", "\u202e", "\ue000", "\uffff"])
def test_questions_and_memory_reject_unicode_controls(repo, control):
    for call in (
        lambda: repo.begin("owner", "topic", CONVERSATION, "key", "a" + control + "b", TOKEN),
        lambda: repo.put_memory("owner", None, "key", "a" + control + "b", 0),
    ):
        with pytest.raises(ChatError, match="^invalid_request$"):
            call()


def test_memory_scope_is_explicit_in_public_projection():
    for scope_key, expected in (("topic", "topic"), ("", "profile")):
        projected = chat_store._memory_public(
            {"scope_key": scope_key, "key": "key", "value": "value", "version": 1}
        )
        assert projected["scope"] == expected
        assert projected["topic_id"] == (scope_key or None)


@pytest.mark.parametrize(
    "deleted,version,expected,value,code",
    [
        (False, 2, 1, "corrected", None),
        (False, 2, 0, "original", "version_conflict"),
        (False, 2, 1, "different", "version_conflict"),
        (True, 3, 2, "corrected", "memory_deleted"),
        (True, 3, 3, "corrected", "memory_deleted"),
    ],
)
def test_unknown_memory_put_recovery_never_rewinds_head(
    repo, monkeypatch, deleted, version, expected, value, code
):
    head = {
        "scope_key": "topic",
        "key": "key",
        "value": None if deleted else "corrected",
        "version": version,
        "deleted": deleted,
    }
    monkeypatch.setattr(repo, "_transaction", lambda: nullcontext(Mock()))
    monkeypatch.setattr(repo, "_owner", Mock(return_value=7))
    monkeypatch.setattr(repo, "_memory_scope", Mock(return_value="topic"))
    monkeypatch.setattr(repo, "_head", Mock(return_value=head))
    write, bump = Mock(), Mock()
    monkeypatch.setattr(repo, "_write_memory", write)
    monkeypatch.setattr(repo, "_bump", bump)
    if code:
        with pytest.raises(ChatError, match=f"^{code}$"):
            repo.put_memory("owner", "topic", "key", value, expected)
    else:
        assert repo.put_memory("owner", "topic", "key", value, expected)["version"] == 2
    write.assert_not_called()
    bump.assert_not_called()


@pytest.mark.parametrize(
    "version,expected,existed", [(1, 0, False), (1, 1, False), (3, 2, True), (3, 3, True)]
)
def test_unknown_memory_delete_preserves_existence_receipt(
    repo, monkeypatch, version, expected, existed
):
    monkeypatch.setattr(repo, "_transaction", lambda: nullcontext(Mock()))
    monkeypatch.setattr(repo, "_owner", Mock(return_value=7))
    monkeypatch.setattr(repo, "_memory_scope", Mock(return_value="topic"))
    monkeypatch.setattr(repo, "_head", Mock(return_value={"deleted": True, "version": version}))
    write, bump = Mock(), Mock()
    monkeypatch.setattr(repo, "_write_memory", write)
    monkeypatch.setattr(repo, "_bump", bump)
    assert repo.delete_memory("owner", "topic", "key", expected) is existed
    write.assert_not_called()
    bump.assert_not_called()


@pytest.mark.parametrize("key", [None, "", "x" * 129, "中", "x\n", "x\0", "\x7f", "\ud800"])
def test_key_validation(repo, key):
    with pytest.raises(ChatError, match="^invalid_request$"):
        repo.begin("owner", "topic", CONVERSATION, key, "question", str(uuid4()))


@pytest.mark.parametrize("value", [None, "", "no-uuid", "f" * 32, " " + CONVERSATION, 42])
def test_strict_uuid_boundary(repo, value):
    for call in (
        lambda: repo.create_conversation("owner", "topic", value, "title"),
        lambda: repo.begin("owner", "topic", CONVERSATION, "key", "q", value),
        lambda: repo.get_response("owner", "topic", value),
        lambda: repo.finish("owner", "topic", RESPONSE, value, result(), None, 0),
    ):
        with pytest.raises(ChatError, match="^invalid_request$"):
            call()


@pytest.mark.parametrize("after,limit", [(-1, 50), (True, 50), (0, 0), (0, 101), (0, True)])
def test_history_has_actual_numeric_bounds(repo, after, limit):
    with pytest.raises(ChatError, match="^invalid_request$"):
        repo.history("owner", "topic", CONVERSATION, after, limit)


@pytest.mark.parametrize("method", ["put_memory", "delete_memory"])
@pytest.mark.parametrize("version", [-1, True, 1.0, "0", 2**63 - 1])
def test_memory_cas_requires_bounded_integer(repo, method, version):
    args = ("owner", None, "key") + (("value",) if method == "put_memory" else ())
    with pytest.raises(ChatError, match="^invalid_request$"):
        getattr(repo, method)(*args, version)


@pytest.mark.parametrize(
    "snapshot",
    [
        {},
        {**SNAPSHOT, "profile_id": "p"},
        {**SNAPSHOT, "data_revision": True},
        {**SNAPSHOT, "index_revision": -1},
        {**SNAPSHOT, "generation_id": "f" * 32},
    ],
)
def test_finish_snapshot_is_exactly_three_fields(repo, snapshot):
    with pytest.raises(ChatError, match="^invalid_request$"):
        repo.finish("owner", "topic", RESPONSE, TOKEN, result(snapshot), snapshot, 0)


@pytest.mark.parametrize(
    "payload",
    [
        result(answer="x" * 32768),
        result(answer="\ud800"),
        result(answer="x\0y"),
        result(usage={"input_tokens": float("nan")}),
        result(context_revision=True),
        result(context_revision=1),
        result(snapshot=SNAPSHOT),
        result(status="answered"),
        result(answer=42),
    ],
)
def test_result_is_bounded_json_bound_to_context(repo, payload):
    with pytest.raises(ChatError, match="^invalid_request$"):
        repo.finish("owner", "topic", RESPONSE, TOKEN, payload, None, 0)


def test_result_uses_utf8_bytes_and_detaches_mutable_input():
    payload = result(answer="中" * 1000)
    value = chat_store._result(payload, None, 0)
    assert value == payload and value is not payload
    payload["usage"]["input_tokens"] = 9
    assert value["usage"]["input_tokens"] == 0


def test_partial_answer_result_keeps_validated_gaps_for_history_and_snapshot_text():
    payload = result(
        snapshot=SNAPSHOT,
        status="partially_answered",
        citations=[PARTIAL_CITATION.copy()],
        unanswered_questions=["周日开放吗？"],
        evidence_assessment={"outcome": "citations_validated", "provided_count": 1},
    )

    stored = chat_store._result(payload, SNAPSHOT, 0)

    assert stored["unanswered_questions"] == ["周日开放吗？"]
    assert chat_store.display_answer_text(stored) == (
        "合成回答\n\n本次未能回答：\n- 周日开放吗？"
    )
    invalid = {**payload, "unanswered_questions": []}
    with pytest.raises(ChatError, match="^invalid_request$"):
        chat_store._result(invalid, SNAPSHOT, 0)


@pytest.mark.parametrize(
    "answer", ["", " \t\n", "中" * 4001, "合成\u202e回答"],
    ids=["empty", "whitespace", "over-limit", "disallowed-control"],
)
def test_finish_rejects_invalid_partial_answer_text_before_db(repo, answer):
    payload = result(
        snapshot=SNAPSHOT,
        status="partially_answered",
        answer=answer,
        citations=[PARTIAL_CITATION.copy()],
        unanswered_questions=["周日开放吗？"],
        evidence_assessment={"outcome": "citations_validated", "provided_count": 1},
    )

    with pytest.raises(ChatError, match="^invalid_request$"):
        repo.finish("owner", "topic", RESPONSE, TOKEN, payload, SNAPSHOT, 0)


@pytest.mark.parametrize(
    "citation",
    [
        {"chunk_id": "a" * 64},
        {**PARTIAL_CITATION, "end": 17},
        {**PARTIAL_CITATION, "start": 249997, "end": 250001},
        {**PARTIAL_CITATION, "start": -1, "end": 3},
    ],
)
def test_partial_answer_rejects_incomplete_or_out_of_bounds_citation(citation):
    payload = result(
        snapshot=SNAPSHOT,
        status="partially_answered",
        citations=[citation],
        unanswered_questions=["周日开放吗？"],
        evidence_assessment={"outcome": "citations_validated", "provided_count": 1},
    )

    with pytest.raises(ChatError, match="^invalid_request$"):
        chat_store._result(payload, SNAPSHOT, 0)


def test_non_partial_answer_keeps_legacy_chunk_id_only_citation_compatibility():
    payload = result(
        snapshot=SNAPSHOT,
        status="answered",
        citations=[{"chunk_id": "a" * 64}],
        evidence_assessment={"outcome": "citations_validated", "provided_count": 1},
    )

    assert chat_store._result(payload, SNAPSHOT, 0)["citations"] == payload["citations"]


def test_public_response_is_json_without_internal_secrets():
    now = datetime.now(timezone.utc)
    row = {
        "response_id": uuid4(),
        "conversation_id": uuid4(),
        "topic_id": "topic",
        "state": "running",
        "question": "q",
        "result": None,
        "error_code": None,
        "created_at": now,
        "updated_at": now,
        "token": "secret",
        "run_id": "secret",
        "request_hash": "secret",
        "key": "secret",
        "owner_id": "secret",
    }
    public = chat_store._public(row)
    assert set(public) == set(chat_store._PUBLIC_RESPONSE)
    assert "secret" not in json.dumps(public)


def test_static_exception_never_echoes_arbitrary_input():
    error = ChatError("postgres://private/body")
    assert str(error) == error.code == "operation_failed"


@pytest.mark.parametrize("failure", ["connect", "execute", "commit"])
def test_transaction_cleanup_and_sanitized_driver_errors(monkeypatch, failure):
    error = psycopg.OperationalError("private dsn and body")
    context = Mock()
    conn = Mock()
    context.__enter__ = Mock(return_value=conn)
    context.__exit__ = Mock(return_value=False)
    connect = Mock(return_value=context)
    if failure == "connect":
        connect.side_effect = error
    elif failure == "execute":
        conn.execute.side_effect = error
    else:
        context.__exit__.side_effect = error
    monkeypatch.setattr("vka_core.queue.psycopg.connect", connect)
    with pytest.raises(ChatError, match="^operation_failed$"):
        ChatRepository(DSN).list_conversations("owner", "topic")
    assert connect.call_args.kwargs["connect_timeout"] == 3
    assert "statement_timeout=5000" in connect.call_args.kwargs["options"]
    if failure != "connect":
        context.__exit__.assert_called_once()
    if failure == "execute":
        assert context.__exit__.call_args.args[0] is psycopg.OperationalError


def test_context_snapshot_checks_all_three_versions():
    scope = {
        "active_generation_id": SNAPSHOT["generation_id"],
        "index_revision": 2,
        "data_revision": 1,
    }
    assert ChatRepository._matches(scope, SNAPSHOT)
    assert ChatRepository._matches(scope, None)
    for field in SNAPSHOT:
        changed = {**SNAPSHOT, field: str(uuid4()) if field == "generation_id" else 3}
        assert not ChatRepository._matches(scope, changed)


@pytest.mark.parametrize("active", [None, uuid4()])
def test_context_projects_current_scope_snapshot_under_same_transaction(repo, monkeypatch, active):
    conn = Mock()
    conn.execute.return_value.fetchall.return_value = []
    monkeypatch.setattr(repo, "_transaction", lambda: nullcontext(conn))
    monkeypatch.setattr(repo, "_owner", Mock(return_value=7))
    monkeypatch.setattr(
        repo,
        "_scope",
        Mock(
            return_value={
                "active_generation_id": active,
                "index_revision": 3,
                "data_revision": 9,
            }
        ),
    )
    monkeypatch.setattr(repo, "_conversation", Mock())
    monkeypatch.setattr(repo, "_memories", Mock(return_value=[]))
    context = repo.context("owner", "topic", CONVERSATION)
    assert context == {
        "revision": 7,
        "snapshot": None
        if active is None
        else {
            "generation_id": str(active),
            "index_revision": 3,
            "data_revision": 9,
        },
        "messages": [],
        "memories": [],
        "context_limited": False,
    }
    repo._scope.assert_called_once_with(conn, "owner", "topic")
    json.dumps(context)

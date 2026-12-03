"""Durable events use the same transaction as the answer, including rollback."""
# ruff: noqa: F811 - imported pytest fixtures are injected by their argument names

import asyncio
from hashlib import sha256
from importlib.resources import files

import psycopg
import pytest
import vka_core.local_search as local_search
from test_chat_store_pg import (  # noqa: F401
    activate,
    begin,
    chat_cluster,
    chat_db,
    finish,
    payload,
    state,
)
from vka_api.chat_models import Response
from vka_core.chat_contracts import display_answer_text
from vka_core.chat_store import ChatError
from vka_core.chat_stream import ChatStreamRepository, StreamError, cursor
from vka_core.grounded_chat import GroundedChatService


def _partial_result(snapshot, citation, unanswered="周日开放吗？"):
    return {
        **payload(snapshot),
        "status": "partially_answered",
        "answer": citation["quote"],
        "citations": [citation],
        "unanswered_questions": [unanswered],
        "evidence_assessment": {"outcome": "citations_validated", "provided_count": 1},
        "model_id": "synthetic-model",
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }


def test_snapshot_before_commit_replays_gapless_utf8_batches(state):
    repo, _, _, dsn = state
    started = begin(state)
    rid = started["response"]["response_id"]
    streams = ChatStreamRepository(dsn)
    before = streams.snapshot("owner", "topic", rid)
    assert before["text"] == "" and before["batch_seq"] == 0
    assert before["cursor"] == cursor(rid, 1)
    answer = ("中文🧪 é\n" * 700).strip()
    data = {**payload(), "answer": answer}
    assert repo.finish("owner", "topic", rid, started["token"], data, None, 0)
    # A new repository simulates reconnect without any in-memory subscription.
    streams = ChatStreamRepository(dsn)
    seen, after = [], before["cursor"]
    while True:
        result = streams.events("owner", "topic", rid, after, limit=2)
        seen += result["events"]
        after = result["cursor"]
        if result["done"]:
            break
    texts = [e for e in seen if e["kind"] == "text"]
    assert "".join(e["text"] for e in texts) == answer
    assert all(0 < len(e["text"].encode()) <= 1024 for e in texts)
    assert [e["batch_seq"] for e in texts] == list(range(1, len(texts) + 1))
    assert [e["stream_seq"] for e in seen] == list(range(2, len(seen) + 2))
    assert seen[-1]["kind"] == "terminal" and seen[-1]["state"] == "succeeded"
    snap = streams.snapshot("owner", "topic", rid)
    assert snap["text"] == answer and snap["cursor"] == after
    assert streams.events("owner", "topic", rid, after) == {
        "events": [],
        "cursor": after,
        "done": True,
    }


def test_partial_answer_history_events_and_reconnect_snapshot_match(state, monkeypatch):
    repo, index, cid, dsn = state
    snapshot = activate(state, text="青岚资料室位于书林路。")
    question = "资料室在哪里？周日开放吗？"
    started = begin(state, question=question)
    rid = started["response"]["response_id"]
    with psycopg.connect(dsn) as conn:
        indexed = conn.execute(
            "SELECT c.chunk_id,v.source_id,v.version_sha256,c.start_offset,c.end_offset,c.text "
            "FROM vka_vector.chunks c "
            "JOIN vka_vector.versions v USING (version_id) "
            "JOIN vka_vector.sources s USING (owner_id,scope_id,source_id) "
            "WHERE v.owner_id='owner' AND v.scope_id='topic' AND NOT s.deleted "
            "AND s.current_version_id=v.version_id LIMIT 1"
        ).fetchone()
    citation = {
        "chunk_id": indexed[0],
        "source_id": indexed[1],
        "version_sha256": indexed[2],
        "start": indexed[3],
        "end": indexed[4],
        "quote": indexed[5],
    }
    result = _partial_result(snapshot, citation)

    assert repo.finish(
        "owner", "topic", rid, started["token"], result, snapshot, 0
    )
    expected = display_answer_text(result)
    history = repo.history("owner", "topic", cid)["messages"]
    stream = ChatStreamRepository(dsn)
    restored = stream.snapshot("owner", "topic", rid)
    replay = stream.events("owner", "topic", rid, cursor(rid, 0))

    assert history[-1]["role"] == "assistant" and history[-1]["text"] == expected
    assert restored["text"] == expected
    replayed_text = "".join(
        event["text"] for event in replay["events"] if event["kind"] == "text"
    )
    assert replayed_text == expected
    profile_id = index.status("owner", "topic")["profile_id"]
    monkeypatch.setattr(local_search, "PROFILE", profile_id)
    search = local_search.SearchService(index, None, None)
    service = GroundedChatService(repo, search)
    saved = repo.get_response("owner", "topic", rid)
    checked = asyncio.run(service._validated_response("owner", "topic", saved))
    public = Response.model_validate(checked)
    assert public.result.status == "partially_answered"
    assert public.result.citations[0].chunk_id == citation["chunk_id"]


@pytest.mark.parametrize("corruption", ["null_snapshot", "off_question"])
def test_partial_replay_rejects_stale_snapshot_or_off_question_gap(state, corruption):
    repo, _, _, dsn = state
    snapshot = activate(state, text="青岚资料室位于书林路。")
    started = begin(state, question="资料室在哪里？周日开放吗？")
    rid = started["response"]["response_id"]
    citation = {
        "chunk_id": "a" * 64,
        "quote": "青岚资料室位于书林路。",
        "source_id": "source",
        "version_sha256": sha256("青岚资料室位于书林路。".encode()).hexdigest(),
        "start": 0,
        "end": 11,
    }
    assert repo.finish(
        "owner",
        "topic",
        rid,
        started["token"],
        _partial_result(snapshot, citation),
        snapshot,
        0,
    )
    with psycopg.connect(dsn) as conn:
        if corruption == "null_snapshot":
            conn.execute(
                "UPDATE vka_chat.responses SET "
                "result=jsonb_set(result,'{snapshot}','null'::jsonb), "
                "snapshot=NULL WHERE response_id=%s",
                (rid,),
            )
        else:
            conn.execute(
                "UPDATE vka_chat.responses SET result=jsonb_set(result,'{unanswered_questions}', "
                "'[\"周六开放吗？\"]'::jsonb) WHERE response_id=%s",
                (rid,),
            )
    streams = ChatStreamRepository(dsn)
    with pytest.raises(StreamError, match="^operation_failed$"):
        streams.snapshot("owner", "topic", rid)
    with pytest.raises(StreamError, match="^operation_failed$"):
        streams.events("owner", "topic", rid, cursor(rid, 0))


def test_assistant_failure_rolls_back_answer_and_text_events(state):
    repo, _, cid, dsn = state
    start = begin(state)
    rid = start["response"]["response_id"]
    stream = ChatStreamRepository(dsn)
    initial = stream.snapshot("owner", "topic", rid)
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "CREATE FUNCTION vka_chat.reject_a() RETURNS trigger LANGUAGE plpgsql "
            "AS $$ BEGIN IF NEW.role='assistant' THEN RAISE EXCEPTION 'synthetic'; "
            "END IF; RETURN NEW; END $$"
        )
        conn.execute(
            "CREATE TRIGGER reject_a BEFORE INSERT ON vka_chat.messages "
            "FOR EACH ROW EXECUTE FUNCTION vka_chat.reject_a()"
        )
    with pytest.raises(ChatError):
        finish(state, start)
    assert stream.snapshot("owner", "topic", rid) == initial
    assert stream.events("owner", "topic", rid, initial["cursor"])["events"] == []
    assert len(repo.history("owner", "topic", cid)["messages"]) == 1
    with psycopg.connect(dsn) as conn:
        conn.execute("DROP TRIGGER reject_a ON vka_chat.messages")
    assert finish(state, start)
    assert len(stream.events("owner", "topic", rid, initial["cursor"])["events"]) == 2


@pytest.mark.parametrize("mutation", ["memory", "source", "conversation"])
def test_stale_or_deleted_content_is_not_replayed(state, mutation):
    repo, index, cid, dsn = state
    snap = activate(state)
    start = begin(state)
    rid = start["response"]["response_id"]
    assert finish(state, start, snap)
    stream = ChatStreamRepository(dsn)
    assert stream.snapshot("owner", "topic", rid)["text"]
    if mutation == "memory":
        repo.put_memory("owner", None, "preference", "new", 0)
    elif mutation == "conversation":
        repo.delete_conversation("owner", "topic", cid)
    else:
        with psycopg.connect(dsn) as conn:
            conn.execute(
                "UPDATE vka_vector.scopes SET data_revision=data_revision+1 "
                "WHERE owner_id='owner' AND scope_id='topic'"
            )
    for read in (
        lambda: stream.snapshot("owner", "topic", rid),
        lambda: stream.events("owner", "topic", rid, cursor(rid, 0)),
    ):
        with pytest.raises(ChatError):
            read()


def test_cursor_isolation_and_cancel_terminal_idempotence(state):
    repo, _, _, dsn = state
    start = begin(state)
    rid = start["response"]["response_id"]
    stream = ChatStreamRepository(dsn)
    for owner, topic in (("other", "topic"), ("owner", "other")):
        with pytest.raises(ChatError, match="not_found"):
            stream.snapshot(owner, topic, rid)
    for bad in (cursor(rid, 2), cursor(rid, 513), f"{rid}:2:1", f"{rid}:1:01", "x:1:0"):
        with pytest.raises(ChatError, match="invalid_cursor"):
            stream.events("owner", "topic", rid, bad)
    repo.cancel("owner", "topic", rid)
    repo.cancel("owner", "topic", rid)
    result = stream.events("owner", "topic", rid, cursor(rid, 0))
    assert [e["kind"] for e in result["events"]] == ["started", "terminal"]
    assert result["done"] and result["events"][-1]["state"] == "cancelled"


def test_upgrade_preserves_old_terminal_history_without_fake_events(state):
    # Rebuild just chat schema as the exact 001 baseline in this owned test database.
    repo, _, cid, dsn = state
    text = files("vka_core").joinpath("chat_sql/001_chat.sql").read_text()
    with psycopg.connect(dsn) as conn:
        conn.execute("DROP SCHEMA vka_chat CASCADE")
        conn.execute("CREATE SCHEMA vka_chat")
        conn.execute(
            "CREATE TABLE vka_chat.migrations(version text PRIMARY KEY,checksum text NOT NULL)"
        )
        conn.execute(text)
        conn.execute(
            "INSERT INTO vka_chat.migrations VALUES ('001_chat.sql',%s)",
            (sha256(text.encode()).hexdigest(),),
        )
    repo.create_conversation("owner", "topic", cid, "old")
    start = begin(state)
    assert finish(state, start)
    old = repo.history("owner", "topic", cid)
    repo.migrate()
    repo.migrate()
    assert repo.history("owner", "topic", cid) == old
    stream = ChatStreamRepository(dsn)
    rid = start["response"]["response_id"]
    snap = stream.snapshot("owner", "topic", rid)
    assert snap["text"] == "合成回答" and snap["cursor"] == cursor(rid, 0)
    assert stream.events("owner", "topic", rid, snap["cursor"])["done"]

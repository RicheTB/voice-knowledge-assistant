"""Durable events use the same transaction as the answer, including rollback."""
# ruff: noqa: F811 - imported pytest fixtures are injected by their argument names

from hashlib import sha256
from importlib.resources import files

import psycopg
import pytest
from test_chat_store_pg import (  # noqa: F401
    activate,
    begin,
    chat_cluster,
    chat_db,
    finish,
    payload,
    state,
)
from vka_core.chat_store import ChatError
from vka_core.chat_stream import ChatStreamRepository, cursor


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

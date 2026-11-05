"""DEV020 author tests: real owned PG, synthetic text, no provider/network calls.

Run via scripts/test_pg_queue.py with PYTEST_ADDOPTS selecting this module and
the required regressions. Imported fixtures create a fresh database per test;
they never accept an unverified ambient application DSN. This is author evidence,
not independent acceptance. Expected excerpts come from the public audit API.
"""
# ruff: noqa: F811 - pytest injects the imported fixtures by argument name

import asyncio
import json
from hashlib import sha256
from importlib.resources import files
from pathlib import Path
from uuid import uuid4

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
from test_grounded_chat_pg import runtime
from test_index_lifecycle_pg import document, profile
from vka_core.chat_contracts import build_prompt
from vka_core.chat_store import ChatError, ChatRepository
from vka_core.grounded_chat import GroundedChatService
from vka_core.import_jobs import import_profile
from vka_core.index_lifecycle import IndexRepository
from vka_core.local_search import SearchService


def audit(repo, conversation, owner="owner", topic="topic"):
    """Exercise pagination too; long audits must remain available in full."""
    messages, after = [], 0
    while True:
        page = repo.history(owner, topic, conversation, after=after, limit=17)
        messages.extend(page["messages"])
        if page["next_after"] is None:
            return messages
        assert page["next_after"] > after
        after = page["next_after"]


def rounds(
    state,
    count,
    *,
    label="round",
    snapshot=None,
    revision=0,
    question=None,
    answer=None,
    owner="owner",
    topic="topic",
    conversation=None,
):
    repo = state[0]
    conversation = conversation or state[2]
    ids = []
    for i in range(count):
        q = question if question is not None else f"{label}-question-{i:02}"
        a = answer if answer is not None else f"{label}-answer-{i:02}"
        started = begin(state, f"{label}-{i}", q, owner, topic, conversation)
        rid = started["response"]["response_id"]
        assert started["created"]
        assert repo.finish(
            owner,
            topic,
            rid,
            started["token"],
            {**payload(snapshot, revision), "answer": a},
            snapshot,
            revision,
        )
        ids.append(rid)
    return ids


def expected_entry(messages, response_id):
    pair = [m for m in messages if m["response_id"] == response_id]
    assert [m["role"] for m in pair] == ["user", "assistant"]
    user, assistant = pair
    return {
        "response_id": response_id,
        "user_seq": user["seq"],
        "assistant_seq": assistant["seq"],
        "question": user["text"][:160],
        "answer": assistant["text"][:240],
        "truncated": len(user["text"]) > 160 or len(assistant["text"]) > 240,
    }


def compact_size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def activate_search(state, key="search-index", *, owner="owner", topic="topic"):
    """Use the real search profile with synthetic unit vectors, never a model load."""
    index = state[1]
    selected = import_profile()
    receipt = index.ingest(
        owner,
        topic,
        selected,
        [document("source", "PostgreSQL用于保存项目资料。")],
        key,
    )
    current = index.status(owner, topic)
    changed = index.activate(
        owner,
        topic,
        receipt["generation_id"],
        selected.profile_id,
        current["index_revision"],
    )
    return {k: changed[k] for k in ("generation_id", "index_revision", "data_revision")}


def check_summary(context, messages, ids, owner="owner", topic="topic", conversation=None):
    summary = context["summary"]
    assert set(summary) == {
        "kind",
        "owner_id",
        "topic_id",
        "conversation_id",
        "context_revision",
        "snapshot",
        "entries",
    }
    assert summary["kind"] == "extractive-v1"
    assert summary["owner_id"] == owner and summary["topic_id"] == topic
    assert summary["conversation_id"] == conversation
    assert summary["context_revision"] == context["revision"]
    assert summary["snapshot"] == context["snapshot"]
    assert summary["entries"] == [expected_entry(messages, rid) for rid in ids]
    assert 1 <= len(ids) <= 12
    assert sum(len(e["question"]) + len(e["answer"]) for e in summary["entries"]) <= 2400
    assert compact_size(summary) <= 6000
    assert context["context_limited"] is True
    return summary


@pytest.mark.parametrize("count", [0, 1, 6, 7, 18, 19, 40])
def test_recent_six_and_twelve_excerpts_have_exact_audit_provenance(state, count):
    repo, _, conversation, _ = state
    snapshot = activate(state)
    ids = rounds(state, count, snapshot=snapshot)
    messages = audit(repo, conversation)
    assert len(messages) == count * 2
    assert [m["seq"] for m in messages] == list(range(1, count * 2 + 1))
    assert all(set(m) == {"seq", "role", "text", "response_id"} for m in messages)
    context = repo.context("owner", "topic", conversation)
    assert context["revision"] == 0 and context["snapshot"] == snapshot
    assert context["messages"] == messages[-12:]
    assert context["memories"] == []  # Conversational content never promotes itself.
    if count <= 6:
        assert "summary" not in context
        assert context["context_limited"] is False
    else:
        check_summary(context, messages, ids[-18:-6], conversation=conversation)
    assert audit(repo, conversation) == messages


@pytest.mark.parametrize(
    ("question", "answer"),
    [
        ("问" * 160, "答" * 240),
        ("问" * 161, "答" * 240),
        ("问" * 160, "答" * 241),
        ("问" * 161, "答" * 241),
    ],
    ids=["exact-prefix", "question-over", "answer-over", "both-over"],
)
def test_prefix_limits_are_characters_with_an_accurate_truncated_flag(state, question, answer):
    repo, _, conversation, _ = state
    ids = rounds(state, 1, label="long", question=question, answer=answer)
    rounds(state, 6, label="recent")
    before = audit(repo, conversation)
    context = repo.context("owner", "topic", conversation)
    check_summary(context, before, ids, conversation=conversation)
    assert before[0]["text"] == question and before[1]["text"] == answer
    assert audit(repo, conversation) == before


@pytest.mark.parametrize("unit", ["a", "汉", "🧪", '"\\\n\t'])
def test_text_and_utf8_json_budgets_choose_complete_newest_pairs(state, unit):
    repo, _, conversation, _ = state
    snapshot = activate(state)
    ids = rounds(state, 18, snapshot=snapshot, question=unit * 170, answer=unit * 250)
    messages = audit(repo, conversation)
    context = repo.context("owner", "topic", conversation)
    selected = [e["response_id"] for e in context["summary"]["entries"]]
    assert selected == ids[12 - len(selected) : 12]
    summary = check_summary(context, messages, selected, conversation=conversation)
    if unit == "a":
        assert selected == ids[6:12]  # Six complete 400-character excerpts fill 2400.
    if unit == "🧪":
        assert len(selected) < 6  # Four-byte characters reach JSON bytes first.
    if len(selected) < 12:
        next_entry = expected_entry(messages, ids[11 - len(selected)])
        expanded = {**summary, "entries": [next_entry, *summary["entries"]]}
        assert (
            sum(len(e["question"]) + len(e["answer"]) for e in expanded["entries"]) > 2400
            or compact_size(expanded) > 6000
        )
    assert audit(repo, conversation) == messages


def test_json_byte_limit_includes_scoped_provenance_with_maximum_length_identifiers(state):
    repo, _, conversation, dsn = state
    owner, topic = "o" * 128, "t" * 128
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO vka_vector.scopes(owner_id,scope_id) VALUES (%s,%s)", (owner, topic)
        )
    repo.create_conversation(owner, topic, conversation, "max scoped identifiers")
    snapshot = activate_search(state, owner=owner, topic=topic)
    ids = rounds(
        state,
        18,
        snapshot=snapshot,
        question='"\\\n\t' * 170,
        answer='"\\\n\t' * 250,
        owner=owner,
        topic=topic,
    )
    messages = audit(repo, conversation, owner, topic)
    context = repo.context(owner, topic, conversation)
    selected = [e["response_id"] for e in context["summary"]["entries"]]
    assert selected == ids[12 - len(selected) : 12]
    check_summary(context, messages, selected, owner, topic, conversation)
    assert audit(repo, conversation, owner, topic) == messages


def test_failed_cancelled_and_running_questions_never_form_excerpts(state):
    repo, _, conversation, _ = state
    good = []
    terminal = []
    for i in range(10):
        good.extend(rounds(state, 1, label=f"good-{i}"))
        start = begin(state, f"bad-{i}", f"must-stay-audit-only-{i}")
        rid = start["response"]["response_id"]
        if i % 2:
            assert repo.cancel("owner", "topic", rid)
        else:
            assert repo.fail("owner", "topic", rid, start["token"], "synthetic_failure")
        assert not finish(state, start)
        terminal.append(rid)
    pending = begin(state, "inflight", "inflight-must-not-be-summarized")
    context = repo.context("owner", "topic", conversation)
    messages = audit(repo, conversation)
    assert len(messages) == 31
    check_summary(context, messages, good[:4], conversation=conversation)
    assert [m["response_id"] for m in context["messages"][::2]] == good[-6:]
    used = {e["response_id"] for e in context["summary"]["entries"]}
    used.update(m["response_id"] for m in context["messages"])
    assert not used.intersection([*terminal, pending["response"]["response_id"]])
    assert sum(m["role"] == "assistant" for m in messages) == 10
    assert audit(repo, conversation) == messages


def test_owner_topic_and_conversation_never_share_excerpts_or_audit(state):
    repo, _, conversation, _ = state
    other_conversation = str(uuid4())
    scopes = [
        ("owner", "topic", conversation),
        ("other", "topic", conversation),
        ("owner", "other", conversation),
        ("owner", "topic", other_conversation),
    ]
    expected = {}
    for i, (owner, topic, cid) in enumerate(scopes):
        if i:
            repo.create_conversation(owner, topic, cid, f"isolation-{i}")
        expected[owner, topic, cid] = rounds(
            state, 8, label=f"scope-{i}", owner=owner, topic=topic, conversation=cid
        )
    for owner, topic, cid in scopes:
        messages = audit(repo, cid, owner, topic)
        context = repo.context(owner, topic, cid)
        ids = expected[owner, topic, cid]
        assert len(messages) == 16
        assert {m["response_id"] for m in messages} == set(ids)
        check_summary(context, messages, ids[:2], owner, topic, cid)
        assert [m["response_id"] for m in context["messages"][::2]] == ids[-6:]
    foreign_id = expected["other", "topic", conversation][0]
    with pytest.raises(ChatError, match="^not_found$"):
        repo.get_response("owner", "topic", foreign_id)


@pytest.mark.parametrize("memory_topic", ["topic", None, "other"])
def test_memory_add_correct_forget_fences_every_prior_revision_without_audit_loss(
    state, memory_topic
):
    repo, _, conversation, _ = state
    all_ids = rounds(state, 7, label="before-memory")
    original_audit = audit(repo, conversation)
    for revision, value in enumerate(["old-preference", "corrected-preference", None], 1):
        late = begin(state, f"late-{revision}", "late question must remain audit only")
        if value is None:
            assert repo.delete_memory("owner", memory_topic, "preference", 2)
        else:
            result = repo.put_memory("owner", memory_topic, "preference", value, revision - 1)
            assert result["version"] == revision
        context = repo.context("owner", "topic", conversation)
        assert context["revision"] == revision
        assert context["messages"] == [] and "summary" not in context
        assert context["context_limited"] is True
        assert not finish(state, late, revision=revision - 1)
        assert (
            repo.get_response("owner", "topic", late["response"]["response_id"])["error_code"]
            == "context_changed"
        )
        values = [m["value"] for m in context["memories"]]
        assert values == ([value] if value is not None and memory_topic != "other" else [])
        new_ids = rounds(state, 7, label=f"revision-{revision}", revision=revision)
        all_ids.extend(new_ids)
        context = ChatRepository(state[3]).context("owner", "topic", conversation)
        messages = audit(repo, conversation)
        check_summary(context, messages, new_ids[:1], conversation=conversation)
        assert [m["response_id"] for m in context["messages"][::2]] == new_ids[-6:]
        assert messages[:14] == original_audit
    assert len(audit(repo, conversation)) == len(all_ids) * 2 + 3
    assert repo.list_memories("owner", memory_topic) == []
    with pytest.raises(ChatError, match="^memory_deleted$"):
        repo.put_memory("owner", memory_topic, "preference", "revive old preference", 3)


def test_other_owner_memory_does_not_invalidate_current_owner_summary(state):
    repo, _, conversation, _ = state
    rounds(state, 7)
    before = repo.context("owner", "topic", conversation)
    repo.put_memory("other", "topic", "preference", "foreign-memory", 0)
    assert repo.context("owner", "topic", conversation) == before


@pytest.mark.parametrize("mutation", ["source-update", "source-delete", "activate", "aba"])
def test_source_changes_cannot_reappear_after_six_new_rounds(state, mutation):
    repo, index, conversation, _ = state
    snapshot = activate(state)
    old_ids = rounds(state, 9, label="old-source", snapshot=snapshot)
    original_audit = audit(repo, conversation)
    assert "summary" in repo.context("owner", "topic", conversation)
    late = begin(state, "late-source", "old-source pending question")
    if mutation == "source-delete":
        assert index.delete_source("owner", "topic", "source")
    elif mutation == "source-update":
        index.ingest(
            "owner",
            "topic",
            profile("pending-update"),
            [document("source", "更新后的资料", sha256("合成资料".encode()).hexdigest())],
            "updated-but-not-activated",
        )
    else:
        activate(state, key="replacement")
        if mutation == "aba":
            index.activate("owner", "topic", snapshot["generation_id"], "chat-p", 2)
    changed = repo.context("owner", "topic", conversation)
    assert changed["snapshot"] != snapshot and changed["revision"] == 0
    if mutation in {"source-update", "source-delete"}:
        assert changed["snapshot"]["generation_id"] == snapshot["generation_id"]
        assert changed["snapshot"]["index_revision"] == snapshot["index_revision"]
        assert changed["snapshot"]["data_revision"] > snapshot["data_revision"]
    assert changed["messages"] == [] and "summary" not in changed
    assert changed["context_limited"] is True
    assert not finish(state, late, snapshot)
    assert (
        repo.get_response("owner", "topic", late["response"]["response_id"])["error_code"]
        == "snapshot_changed"
    )
    new_ids = rounds(state, 6, label="new-source", snapshot=changed["snapshot"])
    after_six = repo.context("owner", "topic", conversation)
    assert [m["response_id"] for m in after_six["messages"][::2]] == new_ids
    assert "summary" not in after_six and after_six["context_limited"] is True
    new_ids += rounds(state, 1, label="new-source-seventh", snapshot=changed["snapshot"])
    after_seven = repo.context("owner", "topic", conversation)
    messages = audit(repo, conversation)
    summary = check_summary(after_seven, messages, new_ids[:1], conversation=conversation)
    assert not {e["response_id"] for e in summary["entries"]}.intersection(old_ids)
    assert [m["response_id"] for m in after_seven["messages"][::2]] == new_ids[-6:]
    assert messages[:18] == original_audit and len(messages) == 33


@pytest.mark.parametrize("new_count", [0, 1, 5])
def test_one_stale_round_anywhere_in_the_recent_six_clears_the_whole_window(state, new_count):
    repo, _, conversation, _ = state
    old = activate(state)
    rounds(state, 8, label="old", snapshot=old)
    new = activate(state, key="new")
    rounds(state, new_count, label="new", snapshot=new)
    before = audit(repo, conversation)
    context = repo.context("owner", "topic", conversation)
    assert context["messages"] == [] and "summary" not in context
    assert context["context_limited"] is True
    assert audit(repo, conversation) == before


def test_older_invalid_snapshot_is_a_barrier_not_a_filter_to_skip(state):
    repo, _, conversation, _ = state
    # Null-snapshot refusal rounds remain valid under the established contract.
    # They must nevertheless not be picked back up beyond the stale source round.
    rounds(state, 3, label="before-any-source")
    first = activate(state)
    rounds(state, 1, label="stale-barrier", snapshot=first)
    current = activate(state, key="current")
    ids = rounds(state, 8, label="current", snapshot=current)
    messages = audit(repo, conversation)
    context = repo.context("owner", "topic", conversation)
    check_summary(context, messages, ids[:2], conversation=conversation)
    assert [m["response_id"] for m in context["messages"][::2]] == ids[-6:]
    assert len(messages) == 24


def test_unbound_legacy_rounds_do_not_reenter_after_first_source_activation(state):
    """Added by main after author handoff: unknown source version is not current."""
    repo, _, conversation, _ = state
    rounds(state, 8, label="legacy-no-snapshot")
    before = audit(repo, conversation)
    assert "summary" in repo.context("owner", "topic", conversation)
    current = activate(state)
    context = repo.context("owner", "topic", conversation)
    assert not context["messages"] and "summary" not in context
    ids = rounds(state, 8, label="current-bound", snapshot=current)
    context = repo.context("owner", "topic", conversation)
    check_summary(context, audit(repo, conversation), ids[:2], conversation=conversation)
    assert audit(repo, conversation)[: len(before)] == before


@pytest.mark.parametrize("deleted", [False, True])
def test_migrated_revision_zero_scope_with_sources_is_not_source_free(pg_dsn, deleted):
    """Main reproduces Newton's static migration concern using original SQL001."""
    initial = files("vka_core").joinpath("vector_sql/001_vectors.sql")
    # Resolve the actual immutable initial migration, without patching its content.
    initial = next(p for p in initial.parent.iterdir() if p.name.startswith("001_"))
    statement = initial.read_text()
    with psycopg.connect(pg_dsn) as conn:
        conn.execute("CREATE SCHEMA vka_vector")
        conn.execute("CREATE TABLE vka_vector.migrations(version text PRIMARY KEY,checksum text)")
        conn.execute(statement)
        conn.execute(
            "INSERT INTO vka_vector.migrations VALUES (%s,%s)",
            (initial.name, sha256(statement.encode()).hexdigest()),
        )
        conn.execute(
            "INSERT INTO vka_vector.sources(owner_id,scope_id,source_id,deleted) "
            "VALUES ('owner','topic','legacy',%s)",
            (deleted,),
        )
        conn.execute(
            "INSERT INTO vka_vector.versions VALUES "
            "('legacy-version','owner','topic','legacy',%s,'旧合成资料')",
            ("a" * 64,),
        )
        conn.execute("UPDATE vka_vector.sources SET current_version_id='legacy-version'")
    index = IndexRepository(pg_dsn)
    index.migrate()
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute(
            "SELECT active_generation_id,index_revision,data_revision FROM vka_vector.scopes"
        ).fetchone() == (None, 0, 0)
    repo = ChatRepository(pg_dsn)
    repo.migrate()
    conversation = str(uuid4())
    repo.create_conversation("owner", "topic", conversation, "legacy migration")
    state = (repo, index, conversation, pg_dsn)
    rounds(state, 8, label="unbound-legacy")
    before = audit(repo, conversation)
    context = repo.context("owner", "topic", conversation)
    assert context["messages"] == [] and "summary" not in context
    assert context["context_limited"]
    assert audit(repo, conversation) == before


def test_context_rebuild_reopen_and_returned_object_mutation_do_not_change_audit(state):
    repo, _, conversation, dsn = state
    snapshot = activate(state)
    ids = rounds(state, 20, snapshot=snapshot)
    before = audit(repo, conversation)
    expected = repo.context("owner", "topic", conversation)
    check_summary(expected, before, ids[-18:-6], conversation=conversation)
    for _ in range(3):
        assert repo.context("owner", "topic", conversation) == expected
        assert ChatRepository(dsn).context("owner", "topic", conversation) == expected
    dirty = repo.context("owner", "topic", conversation)
    dirty["summary"]["entries"][0]["question"] = "injected cached question"
    dirty["summary"]["snapshot"]["data_revision"] = -1
    dirty["messages"].clear()
    assert ChatRepository(dsn).context("owner", "topic", conversation) == expected
    assert audit(repo, conversation) == before
    assert repo.list_memories("owner", None) == []
    assert repo.list_memories("owner", "topic") == []


def test_deleted_long_conversation_rejects_context_and_preserves_physical_audit(state):
    repo, _, conversation, dsn = state
    rounds(state, 20)
    before = audit(repo, conversation)
    assert "summary" in repo.context("owner", "topic", conversation)
    assert repo.delete_conversation("owner", "topic", conversation)
    for method in (repo.context, repo.history):
        with pytest.raises(ChatError, match="^not_found$"):
            method("owner", "topic", conversation)
    with psycopg.connect(dsn) as conn:
        stored = conn.execute(
            "SELECT seq,role,text,response_id FROM vka_chat.messages "
            "WHERE owner_id=%s AND topic_id=%s AND conversation_id=%s ORDER BY seq",
            ("owner", "topic", conversation),
        ).fetchall()
    assert [(m["seq"], m["role"], m["text"], m["response_id"]) for m in before] == [
        (seq, role, text, str(rid)) for seq, role, text, rid in stored
    ]


def test_real_pg_summary_reaches_sdk_as_history_data_without_extra_calls(state):
    repo, index, conversation, _ = state
    snapshot = activate_search(state)
    ids = rounds(state, 8, snapshot=snapshot)
    messages = audit(repo, conversation)
    calls = []
    search = SearchService(
        index,
        Path("/unused"),
        Path("/unused"),
        encoder=lambda *args, **kwargs: [[1.0] + [0.0] * 1023],
    )

    async def scenario():
        model = runtime(calls)
        try:
            service = GroundedChatService(repo, search, model)
            result = await service.answer(
                "owner", "topic", conversation, "sdk", "项目资料存在哪里？"
            )
            assert result["state"] == "succeeded", result
            assert result["result"]["context_limited"] is True
            assert len(calls) == 1
            assert calls[0]["conversation_summary"] == {
                "kind": "extractive-v1",
                "entries": [expected_entry(messages, rid) for rid in ids[:2]],
            }
            assert calls[0]["history"] == [
                {"role": m["role"], "text": m["text"]} for m in messages[-12:]
            ]
            assert compact_size(calls[0]) <= 30000
            assert {c["source_id"] for c in result["result"]["citations"]} == {"source"}
            assert (
                await service.answer("owner", "topic", conversation, "sdk", "项目资料存在哪里？")
                == result
            )
            assert len(calls) == 1
        finally:
            await model.close()

    try:
        asyncio.run(scenario())
    finally:
        search.close()


@pytest.mark.parametrize("empty_evidence", [False, True])
def test_context_to_search_snapshot_change_blocks_sdk_and_persistence(state, empty_evidence):
    repo, index, conversation, _ = state
    snapshot = activate_search(state)
    rounds(state, 7, snapshot=snapshot)
    calls = []
    search = SearchService(
        index,
        Path("/unused"),
        Path("/unused"),
        encoder=lambda *args, **kwargs: [[1.0] + [0.0] * 1023],
    )
    real_search = search.search

    def changed_search(*args):
        activate_search(state, key="racing-activation")
        found = real_search(*args)
        assert found["snapshot"]["index_revision"] != snapshot["index_revision"]
        return {**found, "evidence": []} if empty_evidence else found

    search.search = changed_search

    async def scenario():
        model = runtime(calls)
        try:
            service = GroundedChatService(repo, search, model)
            response = await service.answer(
                "owner", "topic", conversation, "race", "项目资料存在哪里？"
            )
            assert response["state"] == "failed" and response["result"] is None, response
            assert response["error_code"] == "evidence_changed"
            assert calls == []
            assert len(audit(repo, conversation)) == 15
            assert (
                await service.answer("owner", "topic", conversation, "race", "项目资料存在哪里？")
                == response
            )
            assert calls == []
        finally:
            await model.close()

    try:
        asyncio.run(scenario())
    finally:
        search.close()


def test_real_context_prompt_keeps_summary_pairs_whole_under_total_byte_pressure(state):
    repo, _, conversation, _ = state
    rounds(state, 18, question="🧪" * 160, answer="🧪" * 240)
    context = repo.context("owner", "topic", conversation)
    evidence = [
        {
            "chunk_id": f"chunk-{i}",
            "source_id": "source",
            "version_sha256": "a" * 64,
            "start": 0,
            "end": 1200,
            "text": "🧪" * 1200,
        }
        for i in range(5)
    ]
    bundle = build_prompt("🧪" * 1500, context, evidence)
    assert compact_size(bundle.payload) <= 30000
    assert bundle.payload["context_limited"] is True
    if "conversation_summary" in bundle.payload:
        entries = bundle.payload["conversation_summary"]["entries"]
        original = context["summary"]["entries"]
        assert entries and entries == original[-len(entries) :]
    assert audit(repo, conversation)[0]["text"] == "🧪" * 160

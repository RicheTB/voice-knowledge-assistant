"""Real PG tests reuse the standard runner's private cluster and per-test DB.

Standard: .venv/bin/python scripts/test_pg_queue.py
The existing pg_dsn fixture validates that PGTEST_DSN belongs to that owned
scratch cluster and creates a new database per test. No existing user DB is used.

Optional standalone invocation when PGTEST_DSN is absent:
    CHAT_STORE_RUN_PG=1 .venv/bin/pytest tests/integration/test_chat_store_pg.py -q

Standalone requires existing PG17/pgvector 0.8.6 binaries and installs nothing.
Only standalone mode restarts its owned cluster; the standard runner owns its
cluster lifecycle. Without either explicit test path these cases safely skip.
"""

import importlib.util
import os
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
from importlib.resources import files
from pathlib import Path
from threading import Event
from uuid import uuid4

import psycopg
import pytest
import vka_core.chat_store as chat_store
from psycopg import sql
from psycopg.conninfo import make_conninfo
from vka_core.chat_store import ChatError, ChatRepository
from vka_core.index_lifecycle import IndexRepository
from vka_core.queue import QueueRepository


@pytest.fixture(scope="module")
def chat_cluster():
    if os.environ.get("CHAT_STORE_RUN_PG") != "1":
        pytest.skip("Opt in with CHAT_STORE_RUN_PG=1; fixture provisions a NEW private PG17")
    binaries = {}
    for name in ("initdb", "pg_ctl", "postgres"):
        executable = shutil.which(name)
        fallback = Path("/opt/homebrew/opt/postgresql@17/bin") / name
        if executable is None and fallback.is_file():
            executable = str(fallback)
        if executable is None:
            pytest.fail("Existing PostgreSQL 17 binaries required; fixture installs nothing")
        binaries[name] = executable
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PG", "VKA_"))}
    version = subprocess.check_output([binaries["postgres"], "--version"], env=env, text=True)
    assert " 17." in version, "Fixture requires PostgreSQL 17"
    root = Path(tempfile.mkdtemp(prefix="vka-chat-store-pg-", dir="/private/tmp"))
    root.chmod(0o700)
    data, socket, log = root / "data", root / "socket", root / "postgres.log"
    socket.mkdir(mode=0o700)

    def control(action):
        return subprocess.run(
            [binaries["pg_ctl"], "-D", str(data), "-l", str(log), "-m", "fast", "-w", action],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )

    try:
        subprocess.run(
            [
                binaries["initdb"],
                "-D",
                str(data),
                "-U",
                "chat_test",
                "-A",
                "trust",
                "--no-locale",
                "-E",
                "UTF8",
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        with (data / "postgresql.conf").open("a") as stream:
            stream.write("\nlisten_addresses = ''\nunix_socket_permissions = 0700\n")
            stream.write(f"unix_socket_directories = '{socket}'\nmax_connections = 30\n")
        control("start")
        yield {
            "dsn": make_conninfo(host=str(socket), user="chat_test", dbname="postgres"),
            "restart": lambda: control("restart"),
        }
    finally:
        # Stop only this newly allocated cluster; preserve it if shutdown fails.
        if (data / "postmaster.pid").exists():
            control("stop")
        shutil.rmtree(root)


@pytest.fixture
def chat_db(request):
    if os.environ.get("PGTEST_DSN"):
        # Do not use an ambient DSN directly. The shared fixture verifies its
        # private test-cluster root/marker and provisions a fresh database.
        yield request.getfixturevalue("pg_dsn")
        return
    chat_cluster = request.getfixturevalue("chat_cluster")
    name = "chat_" + uuid4().hex
    with psycopg.connect(chat_cluster["dsn"], autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield make_conninfo(chat_cluster["dsn"], dbname=name)
    finally:
        with psycopg.connect(chat_cluster["dsn"], autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture
def state(chat_db):
    index = IndexRepository(chat_db)
    index.migrate()
    with psycopg.connect(chat_db) as conn:
        for owner, topic in (("owner", "topic"), ("owner", "other"), ("other", "topic")):
            conn.execute(
                "INSERT INTO vka_vector.scopes(owner_id,scope_id) VALUES (%s,%s)", (owner, topic)
            )
    repo = ChatRepository(chat_db)
    # Exercise the held-connection path used by the migration CLI, which has
    # psycopg's default tuple row factory rather than the repo's dict rows.
    with psycopg.connect(chat_db) as migration_conn:
        ChatRepository.migrate_on_connection(migration_conn)
    conversation = str(uuid4())
    repo.create_conversation("owner", "topic", conversation, "合成会话")
    return repo, index, conversation, chat_db


def begin(state, key="key", question="合成问题", owner="owner", topic="topic", conversation=None):
    return state[0].begin(owner, topic, conversation or state[2], key, question, str(uuid4()))


def payload(snapshot=None, revision=0):
    return {
        "status": "answered" if snapshot else "insufficient_evidence",
        "answer": "合成回答",
        "citations": [],
        "snapshot": snapshot,
        "context_revision": revision,
        "context_limited": False,
        "usage": {"input_tokens": 0, "output_tokens": 0},
        "model_id": None,
    }


def finish(state, started, snapshot=None, revision=0):
    return state[0].finish(
        "owner",
        "topic",
        started["response"]["response_id"],
        started["token"],
        payload(snapshot, revision),
        snapshot,
        revision,
    )


def downgrade_chat_to_003(conn):
    conn.execute("DROP TABLE vka_chat.knowledge_proposals")
    conn.execute(
        "DELETE FROM vka_chat.migrations "
        "WHERE version='004_knowledge_proposals.sql'"
    )


def downgrade_chat_to_002(conn):
    downgrade_chat_to_003(conn)
    old_sql = files("vka_core").joinpath("chat_sql/002_chat_events.sql").read_text(
        encoding="utf-8"
    )
    old_function = old_sql[
        old_sql.index("CREATE FUNCTION vka_chat.capture_response_event()") :
        old_sql.index("\n\nCREATE TRIGGER chat_response_events")
    ]
    conn.execute("DROP TRIGGER chat_response_events_insert ON vka_chat.responses")
    conn.execute("DROP TRIGGER chat_response_events_update ON vka_chat.responses")
    conn.execute(
        old_function.replace(
            "CREATE FUNCTION vka_chat.capture_response_event()",
            "CREATE OR REPLACE FUNCTION vka_chat.capture_response_event()",
        )
    )
    conn.execute(
        "CREATE TRIGGER chat_response_events AFTER INSERT OR UPDATE OF state "
        "ON vka_chat.responses FOR EACH ROW "
        "EXECUTE FUNCTION vka_chat.capture_response_event()"
    )
    conn.execute(
        "DELETE FROM vka_chat.migrations "
        "WHERE version='003_chat_partial_answer_events.sql'"
    )


def test_pre_004_chat_migration_receipt_shape_remains_readable(state):
    repo, _, _, dsn = state
    local_spec = importlib.util.spec_from_file_location(
        "pg_local_mvp_pre_004_state", Path(__file__).parents[2] / "scripts" / "local_mvp.py"
    )
    local = importlib.util.module_from_spec(local_spec)
    local_spec.loader.exec_module(local)
    with psycopg.connect(dsn) as conn:
        state_value = local._chat_migration_state(conn)
    state_value["manifest"] = local._chat_pre_004_manifest()
    state_value["ledger"] = state_value["manifest"]
    state_value.pop("knowledge_proposals_schema")
    tables = state_value["data_projection"]["tables"]
    tables.pop("knowledge_proposals")
    state_value["data_projection"]["sha256"] = local._migration_json_sha256(tables)
    local._validate_chat_migration_state(state_value)
    assert state_value["manifest"] != repo.migration_manifest()


def activate(state, key="index", text="合成资料", expected=None):
    _, index, _, _ = state
    document = {
        "source_id": "source",
        "version_sha256": sha256(text.encode()).hexdigest(),
        "expected_current_sha256": expected,
        "normalized_text": text,
        "chunker_id": "span-v1",
        "chunks": [
            {
                "key": "chunk",
                "ordinal": 0,
                "start": 0,
                "end": len(text),
                "text": text,
                "vector": [1.0] + [0.0] * 1023,
            }
        ],
    }
    profile = {
        "profile_id": "chat-p",
        "model_revision": "synthetic",
        "assets_sha256": "a" * 64,
        "dimension": 1024,
        "preprocessing": "synthetic-v1",
    }
    receipt = index.ingest("owner", "topic", profile, [document], key)
    current = index.status("owner", "topic")
    changed = index.activate(
        "owner", "topic", receipt["generation_id"], "chat-p", current["index_revision"]
    )
    return {k: changed[k] for k in ("generation_id", "index_revision", "data_revision")}


def test_migrations_are_independent_and_repeatable(state):
    repo, _, _, dsn = state
    queue = QueueRepository(dsn)
    queue.migrate()
    with psycopg.connect(dsn) as conn:
        before = [
            conn.execute(f"SELECT * FROM {schema}.migrations ORDER BY version").fetchall()
            for schema in ("vka_vector", "vka_queue")
        ]
    repo.migrate()
    with psycopg.connect(dsn) as conn:
        assert before == [
            conn.execute(f"SELECT * FROM {schema}.migrations ORDER BY version").fetchall()
            for schema in ("vka_vector", "vka_queue")
        ]
        assert conn.execute(
            "SELECT version FROM vka_chat.migrations ORDER BY version"
        ).fetchall() == [
            ("001_chat.sql",),
            ("002_chat_events.sql",),
            ("003_chat_partial_answer_events.sql",),
            ("004_knowledge_proposals.sql",),
        ]
    assert queue.enqueue("still-independent")


def test_partial_finish_rejects_gap_not_bound_to_locked_question(state, monkeypatch):
    repo, index, _, _ = state
    snapshot = activate(state)
    started = begin(state, question="本周日是否开放？")
    lease = index.acquire("owner", "topic", "chat-p")
    try:
        hit = index.search_leased(
            "owner", "topic", lease["lease_token"], "chat-p", [1.0] + [0.0] * 1023, k=1
        )[0]
        evidence = index.resolve_leased(
            "owner", "topic", lease["lease_token"], "chat-p", [hit["chunk_id"]]
        )[0]
    finally:
        index.release("owner", "topic", lease["lease_token"])
    citation = {
        "chunk_id": evidence["chunk_id"],
        "source_id": evidence["source_id"],
        "version_sha256": evidence["version_sha256"],
        "quote": evidence["text"],
        "start": evidence["start"],
        "end": evidence["end"],
    }
    assert citation["end"] - citation["start"] == len(citation["quote"])

    validated_questions = []
    validate = chat_store.validate_evidence_assessment

    def record_validation(result, *, question=None):
        validated_questions.append(question)
        return validate(result, question=question)

    monkeypatch.setattr(chat_store, "validate_evidence_assessment", record_validation)
    result = {
        **payload(snapshot),
        "status": "partially_answered",
        "citations": [citation],
        "unanswered_questions": ["本周六是否开放？"],
        "evidence_assessment": {"outcome": "citations_validated", "provided_count": 1},
        "model_id": "synthetic-model",
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
    with pytest.raises(ChatError, match="^invalid_request$"):
        repo.finish(
            "owner",
            "topic",
            started["response"]["response_id"],
            started["token"],
            result,
            snapshot,
            0,
        )
    assert validated_questions == [None, "本周日是否开放？"]
    saved = repo.get_response("owner", "topic", started["response"]["response_id"])
    assert saved["state"] == "running"
    assert saved["result"] is None


def test_existing_chat_002_database_upgrades_without_rewriting_ledger_or_events(
    state,
):
    repo, _, _, dsn = state
    started = begin(state, key="pre-003", question="迁移前的合成问题")
    response_id = started["response"]["response_id"]
    with psycopg.connect(dsn) as conn:
        before_ledger = conn.execute(
            "SELECT version,checksum FROM vka_chat.migrations ORDER BY version"
        ).fetchall()
        before_events = conn.execute(
            "SELECT stream_seq,kind,batch_seq,text,state FROM vka_chat.response_events "
            "WHERE response_id=%s ORDER BY stream_seq",
            (response_id,),
        ).fetchall()
        assert [row[0] for row in before_ledger] == [
            "001_chat.sql",
            "002_chat_events.sql",
            "003_chat_partial_answer_events.sql",
        ]
        downgrade_chat_to_002(conn)

    # Upgrade an existing 002 schema through the tuple-row held connection.
    with psycopg.connect(dsn) as migration_conn:
        ChatRepository.migrate_on_connection(migration_conn)
    with psycopg.connect(dsn) as conn:
        after_ledger = conn.execute(
            "SELECT version,checksum FROM vka_chat.migrations ORDER BY version"
        ).fetchall()
        after_events = conn.execute(
            "SELECT stream_seq,kind,batch_seq,text,state FROM vka_chat.response_events "
            "WHERE response_id=%s ORDER BY stream_seq",
            (response_id,),
        ).fetchall()
    assert after_ledger[:2] == before_ledger[:2]
    assert after_ledger[2][0] == "003_chat_partial_answer_events.sql"
    assert after_events == before_events

    from vka_core.billing import BillingRepository

    QueueRepository(dsn).migrate()
    BillingRepository(dsn).migrate()
    local_spec = importlib.util.spec_from_file_location(
        "pg_local_mvp", Path(__file__).parents[2] / "scripts" / "local_mvp.py"
    )
    local = importlib.util.module_from_spec(local_spec)
    local_spec.loader.exec_module(local)

    with psycopg.connect(dsn) as conn:
        assert local.verify_migrations(conn)["vka_chat"] == repo.migration_manifest()

    repo.migrate()
    with psycopg.connect(dsn) as conn:
        assert conn.execute(
            "SELECT version,checksum FROM vka_chat.migrations ORDER BY version"
        ).fetchall() == after_ledger
        assert conn.execute(
            "SELECT stream_seq,kind,batch_seq,text,state FROM vka_chat.response_events "
            "WHERE response_id=%s ORDER BY stream_seq",
            (response_id,),
        ).fetchall() == after_events


@pytest.mark.parametrize("baseline", ["002", "003"])
def test_local_chat_migration_command_upgrades_002_with_confirmed_baseline(
    baseline, state, tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from vka_core.billing import BillingRepository

    repo, _, _, dsn = state
    started = begin(state, key="local-002", question="本机升级前的合成问题")
    finish(state, started)
    with psycopg.connect(dsn) as conn:
        before_events = conn.execute(
            "SELECT stream_seq,kind,batch_seq,text,state FROM vka_chat.response_events "
            "WHERE response_id=%s ORDER BY stream_seq",
            (started["response"]["response_id"],),
        ).fetchall()
        (downgrade_chat_to_002 if baseline == "002" else downgrade_chat_to_003)(conn)

    QueueRepository(dsn).migrate()
    BillingRepository(dsn).migrate()
    local_spec = importlib.util.spec_from_file_location(
        "pg_local_mvp_local_chat", Path(__file__).parents[2] / "scripts" / "local_mvp.py"
    )
    local = importlib.util.module_from_spec(local_spec)
    local_spec.loader.exec_module(local)

    root = tmp_path / "normal-root"
    root.mkdir(mode=0o700)
    config = {
        "root": str(root),
        "system_id": "7412345678901234567",
        "restore_hold": False,
        "ready": True,
        "pg_bin": "/usr/bin",
        "api_port": 18433,
        "redis_bin": "/usr/bin/redis-server",
    }

    @contextmanager
    def open_test_database(*_args, **_kwargs):
        with psycopg.connect(dsn) as conn:
            yield conn, False

    monkeypatch.setattr(local, "config", lambda _root: config)
    monkeypatch.setattr(local, "assert_source_runtime_stopped", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(local, "_migration_root_database", open_test_database)

    source_client_count = local._source_database_client_count
    monkeypatch.setattr(local, "_source_database_client_count", lambda _conn: 1)
    with pytest.raises(local.LocalError, match="^source_database_clients_present$"):
        local.migrate_chat_local(
            SimpleNamespace(
                root=root,
                inspect=True,
                confirm_root=None,
                expected_chat_ledger_sha256=None,
            )
        )
    assert not (root / "chat-local-migration-v2-intent.json").exists()
    monkeypatch.setattr(local, "_source_database_client_count", source_client_count)

    inspection = local.migrate_chat_local(
        SimpleNamespace(
            root=root,
            inspect=True,
            confirm_root=None,
            expected_chat_ledger_sha256=None,
        )
    )
    assert inspection["status"] == "chat_migration_inspection_ready"
    assert inspection["upgrade_required"] is True

    apply_args = SimpleNamespace(
        root=root,
        inspect=False,
        confirm_root=str(root),
        expected_chat_ledger_sha256=inspection["current_ledger_sha256"],
    )
    write_private = local._write_private_bytes

    def fail_after_database_commit(path, raw, *, create=False):
        if Path(path) == root / "chat-local-migration-v2-report.json":
            raise OSError("synthetic crash before local migration report")
        return write_private(path, raw, create=create)

    monkeypatch.setattr(local, "_write_private_bytes", fail_after_database_commit)
    with pytest.raises(OSError, match="synthetic crash"):
        local.migrate_chat_local(apply_args)
    monkeypatch.setattr(local, "_write_private_bytes", write_private)
    assert (root / "chat-local-migration-v2-intent.json").is_file()
    assert not (root / "chat-local-migration-v2-report.json").exists()

    with psycopg.connect(dsn) as conn:
        conn.execute("INSERT INTO vka_chat.owner_context(owner_id) VALUES ('post-crash-write')")
    with pytest.raises(local.LocalError, match="^migration_chat_data_changed$"):
        local.migrate_chat_local(apply_args)
    with psycopg.connect(dsn) as conn:
        conn.execute("DELETE FROM vka_chat.owner_context WHERE owner_id='post-crash-write'")

    result = local.migrate_chat_local(apply_args)
    assert result["status"] == "chat_migration_verified"
    assert (root / "chat-local-migration-v2-intent.json").stat().st_mode & 0o777 == 0o600
    assert (root / "chat-local-migration-v2-report.json").stat().st_mode & 0o777 == 0o600

    with psycopg.connect(dsn) as conn:
        assert local.verify_migrations(conn)["vka_chat"] == repo.migration_manifest()
        assert conn.execute(
            "SELECT stream_seq,kind,batch_seq,text,state FROM vka_chat.response_events "
            "WHERE response_id=%s ORDER BY stream_seq",
            (started["response"]["response_id"],),
        ).fetchall() == before_events

    replay = local.migrate_chat_local(apply_args)
    assert replay["status"] == "chat_migration_already_verified"

    current_root = tmp_path / "current-schema-root"
    current_root.mkdir(mode=0o700)
    current_config = {**config, "root": str(current_root)}
    monkeypatch.setattr(local, "config", lambda _root: current_config)
    admission_transitions = []

    @contextmanager
    def open_current_database(*_args, **kwargs):
        admission_transitions.append(kwargs["final_admission"])
        with psycopg.connect(dsn) as conn:
            yield conn, True

    monkeypatch.setattr(local, "_migration_root_database", open_current_database)
    current_inspection = local.migrate_chat_local(
        SimpleNamespace(
            root=current_root,
            inspect=True,
            confirm_root=None,
            expected_chat_ledger_sha256=None,
        )
    )
    assert current_inspection["upgrade_required"] is False
    current_result = local.migrate_chat_local(
        SimpleNamespace(
            root=current_root,
            inspect=False,
            confirm_root=str(current_root),
            expected_chat_ledger_sha256=current_inspection["current_ledger_sha256"],
        )
    )
    assert current_result["status"] == "chat_schema_already_current"
    assert admission_transitions[-2:] == [False, True]


@pytest.mark.parametrize(
    "case,code", [("checksum", "migration_checksum"), ("unknown", "migration_unknown")]
)
def test_migration_drift_rejected(state, case, code):
    repo, _, _, dsn = state
    with psycopg.connect(dsn) as conn:
        if case == "checksum":
            conn.execute("UPDATE vka_chat.migrations SET checksum='wrong'")
        else:
            conn.execute("INSERT INTO vka_chat.migrations VALUES ('future.sql','wrong')")
    with pytest.raises(ChatError, match=f"^{code}$"):
        repo.migrate()


@pytest.mark.parametrize("empty_ledger", [False, True])
def test_unknown_schema_not_adopted(chat_db, empty_ledger):
    with psycopg.connect(chat_db) as conn:
        conn.execute("CREATE SCHEMA vka_chat")
        if empty_ledger:
            conn.execute("CREATE TABLE vka_chat.migrations(version text,checksum text)")
    with pytest.raises(ChatError):
        ChatRepository(chat_db).migrate()
    with psycopg.connect(chat_db) as conn:
        assert conn.execute("SELECT to_regclass('vka_chat.responses')").fetchone()[0] is None


def test_no_automatic_migration_or_topic_creation(chat_db):
    repo = ChatRepository(chat_db)
    with pytest.raises(ChatError, match="^operation_failed$"):
        repo.create_conversation("owner", "topic", str(uuid4()), "title")
    with psycopg.connect(chat_db) as conn:
        assert conn.execute("SELECT to_regnamespace('vka_chat')").fetchone()[0] is None
    IndexRepository(chat_db).migrate()
    repo.migrate()
    with pytest.raises(ChatError, match="^not_found$"):
        repo.create_conversation("owner", "topic", str(uuid4()), "title")


def test_canonical_question_idempotency_and_unknown_recovery(state):
    repo = state[0]
    started = begin(state, question=" e\u0301\r\nx ")
    recovered = begin(state, question="é\nx")
    assert started["created"] and not recovered["created"] and "token" not in recovered
    assert recovered["response"] == started["response"]
    assert repo.get_by_key("owner", "topic", state[2], "key") == started["response"]
    with pytest.raises(ChatError, match="^idempotency_conflict$"):
        begin(state, question="different")
    assert len(repo.history("owner", "topic", state[2])["messages"]) == 1
    assert finish(state, started)
    assert begin(state, question="é\nx")["response"]["state"] == "succeeded"


def test_concurrent_same_key_creates_one_response_and_one_message(state):
    with ThreadPoolExecutor(max_workers=6) as pool:
        calls = list(pool.map(lambda _: begin(state), range(6)))
    assert sum(c["created"] for c in calls) == 1
    assert len({c["response"]["response_id"] for c in calls}) == 1
    assert sum("token" in c for c in calls) == 1
    assert len(state[0].history("owner", "topic", state[2])["messages"]) == 1


def test_concurrent_different_key_enforces_single_running(state):
    def attempt(i):
        try:
            return begin(state, key=str(i))
        except ChatError as error:
            assert error.code == "conversation_busy"
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        calls = list(pool.map(attempt, range(4)))
    assert sum(c is not None for c in calls) == 1
    winner = next(c for c in calls if c is not None)
    assert state[0].cancel("owner", "topic", winner["response"]["response_id"])
    assert begin(state, key="new")["created"]


def test_history_full_pagination_context_six_valid_rounds_and_public_projection(state):
    repo, _, conversation, _ = state
    for i in range(9):
        assert finish(state, begin(state, key=str(i), question=f"question-{i}"))
    failed = begin(state, key="failed")
    assert repo.fail(
        "owner", "topic", failed["response"]["response_id"], failed["token"], "unknown"
    )
    messages, after = [], 0
    while True:
        page = repo.history("owner", "topic", conversation, after=after, limit=3)
        assert len(page["messages"]) <= 3
        messages.extend(page["messages"])
        after = page["next_after"]
        if after is None:
            break
    assert [m["seq"] for m in messages] == list(range(1, 20))
    assert all(set(m) == {"seq", "role", "text", "response_id"} for m in messages)
    context = repo.context("owner", "topic", conversation)
    assert context["revision"] == 0 and len(context["messages"]) == 12
    assert context["messages"][0]["text"] == "question-3"
    assert context["messages"][-1]["role"] == "assistant"
    assert not {"token", "run_id"} & set(failed["response"])


def test_context_exposes_current_snapshot_even_for_refusal_without_citations(state):
    repo, _, conversation, _ = state
    assert repo.context("owner", "topic", conversation)["snapshot"] is None
    snapshot = activate(state)
    started = begin(state)
    refusal = {**payload(snapshot), "status": "insufficient_evidence", "citations": []}
    assert repo.finish(
        "owner", "topic", started["response"]["response_id"], started["token"], refusal, snapshot, 0
    )
    assert repo.context("owner", "topic", conversation)["snapshot"] == snapshot
    changed = activate(state, key="switched")
    context = repo.context("owner", "topic", conversation)
    assert context["snapshot"] == changed and context["snapshot"] != snapshot
    assert context["revision"] == 0 and context["messages"] == []
    assert len(repo.history("owner", "topic", conversation)["messages"]) == 2


def test_owner_topic_isolation_and_explicit_profile(state):
    repo, _, conversation, _ = state
    for owner, topic in (("owner", "other"), ("other", "topic")):
        repo.create_conversation(owner, topic, conversation, "same-id")
        repo.put_memory(owner, topic, "key", f"{owner}/{topic}", 0)
    started = begin(state)
    response_id = started["response"]["response_id"]
    for owner, topic in (("owner", "other"), ("other", "topic")):
        assert repo.history(owner, topic, conversation)["messages"] == []
        assert repo.get_by_key(owner, topic, conversation, "key") is None
        with pytest.raises(ChatError, match="^not_found$"):
            repo.get_response(owner, topic, response_id)
        with pytest.raises(ChatError, match="^not_found$"):
            repo.cancel(owner, topic, response_id)
    repo.put_memory("owner", "topic", "key", "topic-only", 0)
    assert repo.list_memories("owner", None) == []
    repo.put_memory("owner", None, "key", "explicit-profile", 0)
    assert {m["scope"] for m in repo.context("owner", "topic", conversation)["memories"]} == {
        "profile",
        "topic",
    }
    assert repo.list_memories("other", None) == []


@pytest.mark.parametrize("terminal", ["cancel", "fail", "expired"])
def test_terminal_states_fence_late_finish_and_same_key_retry(state, terminal):
    repo, _, _, dsn = state
    started = begin(state)
    response_id = started["response"]["response_id"]
    if terminal == "cancel":
        assert repo.cancel("owner", "topic", response_id)
        assert repo.cancel("owner", "topic", response_id)
    elif terminal == "fail":
        assert repo.fail("owner", "topic", response_id, started["token"], "unknown")
    else:
        with psycopg.connect(dsn) as conn:
            conn.execute(
                "UPDATE vka_chat.responses SET deadline_at=clock_timestamp()-"
                "interval '1 second' WHERE response_id=%s",
                (response_id,),
            )
        assert repo.recover_expired("other") == 0
        assert repo.recover_expired("owner") == 1
        assert repo.recover_expired("owner") == 0
        assert (
            repo.get_response("owner", "topic", response_id)["error_code"] == "process_interrupted"
        )
    assert not finish(state, started)
    assert not repo.fail("owner", "topic", response_id, started["token"], "late")
    assert not begin(state)["created"]
    assert "token" not in begin(state)
    assert begin(state, key="fresh")["created"]


def test_wrong_token_and_expiry_at_finish(state):
    repo, _, _, dsn = state
    started = begin(state)
    wrong = {**started, "token": str(uuid4())}
    assert not finish(state, wrong)
    assert (
        repo.get_response("owner", "topic", started["response"]["response_id"])["state"]
        == "running"
    )
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "UPDATE vka_chat.responses SET deadline_at=clock_timestamp()-interval '1 second'"
        )
    assert not finish(state, started)
    assert (
        repo.get_response("owner", "topic", started["response"]["response_id"])["state"] == "failed"
    )


def test_recovery_has_hard_batch_limit_and_owner_isolation(state):
    repo, _, _, dsn = state
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO vka_chat.conversations(owner_id,topic_id,conversation_id,title) "
            "SELECT 'owner','topic',gen_random_uuid(),'expired' FROM generate_series(1,101)"
        )
        conn.execute(
            "INSERT INTO vka_chat.conversations(owner_id,topic_id,conversation_id,title) "
            "VALUES ('other','topic',gen_random_uuid(),'expired')"
        )
        conn.execute(
            "INSERT INTO vka_chat.responses(response_id,owner_id,topic_id,conversation_id,key,"
            "request_hash,question,run_id,token,state,context_revision,deadline_at) "
            "SELECT gen_random_uuid(),owner_id,topic_id,conversation_id,'key',repeat('a',64),"
            "'question',gen_random_uuid(),gen_random_uuid(),'running',0,"
            "clock_timestamp()-interval '1 second' FROM vka_chat.conversations "
            "WHERE title='expired'"
        )
    assert repo.recover_expired("owner") == 100
    assert repo.recover_expired("owner") == 1
    assert repo.recover_expired("owner") == 0
    assert repo.recover_expired("other") == 1


def test_conversation_listing_is_keyset_paginated_and_bounded(state):
    repo, _, _, dsn = state
    repo.create_conversation("owner", "topic", "00000000-0000-0000-0000-000000000000", "nil-id")
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO vka_chat.conversations(owner_id,topic_id,conversation_id,title) "
            "SELECT 'owner','topic',gen_random_uuid(),'page' FROM generate_series(1,52)"
        )
    page = repo.list_conversations("owner", "topic")
    assert len(page["conversations"]) == 50 and page["next_after"] is not None
    tail = repo.list_conversations("owner", "topic", page["next_after"])
    assert len(tail["conversations"]) == 4 and tail["next_after"] is None
    ids = [c["conversation_id"] for c in page["conversations"] + tail["conversations"]]
    assert len(set(ids)) == len(ids) == 54 and ids == sorted(ids)
    assert ids[0] == "00000000-0000-0000-0000-000000000000"


def test_memory_live_head_cap_is_real_and_correction_at_cap_is_allowed(state):
    repo, _, _, dsn = state
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO vka_chat.memory_versions(owner_id,scope_key,key,version,value,deleted) "
            "SELECT 'owner','topic','key-'||n,1,'value',false FROM generate_series(1,100) AS n"
        )
        conn.execute(
            "INSERT INTO vka_chat.memory_heads SELECT owner_id,scope_key,key,version "
            "FROM vka_chat.memory_versions"
        )
    assert len(repo.list_memories("owner", "topic")) == 100
    with pytest.raises(ChatError, match="^memory_limit$"):
        repo.put_memory("owner", "topic", "over-cap", "value", 0)
    assert repo.put_memory("owner", "topic", "key-1", "corrected", 1)["version"] == 2
    assert repo.delete_memory("owner", "topic", "key-2", 1)
    assert repo.put_memory("owner", "topic", "new", "value", 0)["version"] == 1
    assert len(repo.list_memories("owner", "topic")) == 100


def test_memory_versions_replay_correction_delete_and_no_resurrection(state):
    repo, _, conversation, dsn = state
    first = repo.put_memory("owner", "topic", "preference", "original", 0)
    assert first["version"] == 1
    assert repo.put_memory("owner", "topic", "preference", "original", 0) == first
    assert repo.context("owner", "topic", conversation)["revision"] == 1
    second = repo.put_memory("owner", "topic", "preference", "corrected", 1)
    assert second["version"] == 2
    assert repo.put_memory("owner", "topic", "preference", "corrected", 1) == second
    assert repo.context("owner", "topic", conversation)["revision"] == 2
    with pytest.raises(ChatError, match="^version_conflict$"):
        repo.put_memory("owner", "topic", "preference", "original", 0)
    assert repo.delete_memory("owner", "topic", "preference", 2)
    assert repo.delete_memory("owner", "topic", "preference", 2)
    assert repo.delete_memory("owner", "topic", "preference", 3)
    assert repo.context("owner", "topic", conversation)["revision"] == 3
    assert repo.list_memories("owner", "topic") == []
    for version in (0, 1, 2, 3):
        with pytest.raises(ChatError, match="^memory_deleted$"):
            repo.put_memory("owner", "topic", "preference", "late", version)
    with psycopg.connect(dsn) as conn:
        assert conn.execute(
            "SELECT version,value,deleted FROM vka_chat.memory_versions ORDER BY version"
        ).fetchall() == [(1, "original", False), (2, "corrected", False), (3, None, True)]


def test_delete_before_create_fences_unknown_late_put(state):
    repo = state[0]
    assert not repo.delete_memory("owner", None, "never", 0)
    assert not repo.delete_memory("owner", None, "never", 0)
    with pytest.raises(ChatError, match="^memory_deleted$"):
        repo.put_memory("owner", None, "never", "late", 0)


def test_concurrent_memory_compare_and_set_has_one_winner(state):
    repo = state[0]
    repo.put_memory("owner", "topic", "key", "initial", 0)

    def change(i):
        try:
            return repo.put_memory("owner", "topic", "key", f"value-{i}", 1)
        except ChatError as error:
            assert error.code == "version_conflict"
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = list(pool.map(change, range(2)))
    assert sum(c is not None for c in calls) == 1


@pytest.mark.parametrize(
    "mutation", ["topic_memory", "profile_memory", "other_topic_memory", "delete"]
)
def test_owner_revision_fences_old_questions_and_late_finish(state, mutation):
    repo, _, conversation, _ = state
    assert finish(state, begin(state))
    started = begin(state, key="late")
    if mutation == "delete":
        other_conversation = str(uuid4())
        repo.create_conversation("owner", "other", other_conversation, "other")
        assert repo.delete_conversation("owner", "other", other_conversation)
    else:
        topic = {"topic_memory": "topic", "profile_memory": None, "other_topic_memory": "other"}[
            mutation
        ]
        repo.put_memory("owner", topic, "key", "value", 0)
    assert repo.context("owner", "topic", conversation)["messages"] == []
    assert len(repo.history("owner", "topic", conversation)["messages"]) == 3
    assert not finish(state, started)
    assert repo.get_response("owner", "topic", started["response"]["response_id"])[
        "error_code"
    ] == ("context_changed")


@pytest.mark.parametrize("mutation", ["delete_source", "update_source", "switch", "aba"])
def test_source_versions_clear_old_user_and_assistant_and_fence_finish(state, mutation):
    repo, index, conversation, _ = state
    snapshot = activate(state)
    assert finish(state, begin(state), snapshot)
    assert len(repo.context("owner", "topic", conversation)["messages"]) == 2
    started = begin(state, key="late")
    if mutation == "delete_source":
        assert index.delete_source("owner", "topic", "source")
    elif mutation == "update_source":
        activate(
            state, key="updated", text="更新资料", expected=sha256("合成资料".encode()).hexdigest()
        )
    else:
        activate(state, key="other-generation")
        if mutation == "aba":
            index.activate("owner", "topic", snapshot["generation_id"], "chat-p", 2)
    assert repo.context("owner", "topic", conversation)["messages"] == []
    assert len(repo.history("owner", "topic", conversation)["messages"]) == 3
    assert not finish(state, started, snapshot)
    assert repo.get_response("owner", "topic", started["response"]["response_id"])[
        "error_code"
    ] == ("snapshot_changed")


def test_finish_and_memory_delete_are_serialized_without_late_revival(state):
    repo, _, conversation, _ = state
    repo.put_memory("owner", None, "key", "forget me", 0)
    started = begin(state)
    with ThreadPoolExecutor(max_workers=2) as pool:
        publishing = pool.submit(finish, state, started, None, 1)
        deleting = pool.submit(repo.delete_memory, "owner", None, "key", 1)
        assert deleting.result()
        publishing.result()  # Either order is valid; deletion always fences future context.
    context = repo.context("owner", "topic", conversation)
    assert context["revision"] == 2 and context["messages"] == [] and context["memories"] == []
    assert not finish(state, started, None, 1)


def test_finish_rechecks_snapshot_after_acquiring_the_vector_scope_lock(state, monkeypatch):
    repo, index, _, dsn = state
    snapshot = activate(state)
    started = begin(state)
    entered = Event()
    original = repo._scope

    def observed_scope(*args):
        entered.set()
        return original(*args)

    monkeypatch.setattr(repo, "_scope", observed_scope)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with psycopg.connect(dsn) as conn:
            index._lock_scope(conn, "owner", "topic")
            pending = pool.submit(finish, state, started, snapshot)
            assert entered.wait(1)
            assert not pending.done()
            conn.execute(
                "UPDATE vka_vector.scopes SET data_revision=data_revision+1 "
                "WHERE owner_id='owner' AND scope_id='topic'"
            )
        assert pending.result(timeout=3) is False
    assert repo.get_response("owner", "topic", started["response"]["response_id"])[
        "error_code"
    ] == ("snapshot_changed")


def test_conversation_delete_hides_history_keys_responses_and_cancels_running(state):
    repo, _, conversation, dsn = state
    assert finish(state, begin(state))
    started = begin(state, key="running")
    assert repo.delete_conversation("owner", "topic", conversation)
    assert not repo.delete_conversation("owner", "topic", conversation)
    assert repo.list_conversations("owner", "topic")["conversations"] == []
    for call in (
        lambda: repo.history("owner", "topic", conversation),
        lambda: repo.context("owner", "topic", conversation),
        lambda: repo.get_by_key("owner", "topic", conversation, "key"),
        lambda: repo.get_response("owner", "topic", started["response"]["response_id"]),
        lambda: repo.create_conversation("owner", "topic", conversation, "合成会话"),
    ):
        with pytest.raises(ChatError, match="^not_found$"):
            call()
    with psycopg.connect(dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_chat.messages").fetchone()[0] == 3
        assert conn.execute(
            "SELECT state,token FROM vka_chat.responses WHERE response_id=%s",
            (started["response"]["response_id"],),
        ).fetchone() == ("cancelled", None)


def test_message_insert_failure_rolls_back_response_and_sequence(state):
    repo, _, conversation, dsn = state
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "CREATE FUNCTION vka_chat.reject_message() RETURNS trigger LANGUAGE plpgsql "
            "AS $$ BEGIN RAISE EXCEPTION 'private injected body'; END $$"
        )
        conn.execute(
            "CREATE TRIGGER reject_message BEFORE INSERT ON vka_chat.messages "
            "FOR EACH ROW EXECUTE FUNCTION vka_chat.reject_message()"
        )
    with pytest.raises(ChatError, match="^operation_failed$"):
        begin(state)
    assert repo.get_by_key("owner", "topic", conversation, "key") is None
    with psycopg.connect(dsn) as conn:
        assert conn.execute("SELECT next_seq FROM vka_chat.conversations").fetchone()[0] == 0
        conn.execute("DROP TRIGGER reject_message ON vka_chat.messages")
    assert begin(state)["created"]


def test_finish_insert_failure_rolls_back_result_and_keeps_token_usable(state):
    repo, _, conversation, dsn = state
    started = begin(state)
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "CREATE FUNCTION vka_chat.reject_assistant() RETURNS trigger LANGUAGE plpgsql "
            "AS $$ BEGIN IF NEW.role='assistant' THEN RAISE EXCEPTION 'private body'; "
            "END IF; RETURN NEW; END $$"
        )
        conn.execute(
            "CREATE TRIGGER reject_assistant BEFORE INSERT ON vka_chat.messages "
            "FOR EACH ROW EXECUTE FUNCTION vka_chat.reject_assistant()"
        )
    with pytest.raises(ChatError, match="^operation_failed$"):
        finish(state, started)
    response = repo.get_response("owner", "topic", started["response"]["response_id"])
    assert response["state"] == "running" and response["result"] is None
    assert len(repo.history("owner", "topic", conversation)["messages"]) == 1
    with psycopg.connect(dsn) as conn:
        conn.execute("DROP TRIGGER reject_assistant ON vka_chat.messages")
    assert finish(state, started)


def test_persistence_after_reopen_and_optional_owned_cluster_restart(state, request):
    repo, _, conversation, dsn = state
    started = begin(state)
    assert finish(state, started)
    repo.put_memory("owner", None, "key", "persistent", 0)
    expected = repo.history("owner", "topic", conversation)
    if not os.environ.get("PGTEST_DSN"):
        request.getfixturevalue("chat_cluster")["restart"]()
    reopened = ChatRepository(dsn)
    assert reopened.history("owner", "topic", conversation) == expected
    assert reopened.get_by_key("owner", "topic", conversation, "key")["state"] == "succeeded"
    assert reopened.list_memories("owner", None)[0]["value"] == "persistent"

"""Real atomic import publication, fencing and legacy queue isolation."""

import time
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from importlib.resources import files
from threading import Event

import psycopg
import pytest
from vka_core import import_jobs, queue
from vka_core.embedding_eval import PROFILE
from vka_core.import_jobs import ImportJobError, ImportRepository, load_documents
from vka_core.index_lifecycle import IndexRepository
from vka_core.queue import QueueError, QueueRepository


@pytest.fixture
def repo(pg_dsn):
    repo = ImportRepository(pg_dsn)
    repo.migrate()
    return repo


def docs(tmp_path, pairs=None):
    entries = []
    for source, text in (pairs or {"a": "合成资料：索引使用PostgreSQL。"}).items():
        path = tmp_path / (source + ".txt")
        path.write_text(text)
        entries.append(dict(source_id=source, path=str(path)))
    return load_documents(entries)


def submit(repo, tmp_path, key="first", pairs=None):
    return repo.submit("o", "s", docs(tmp_path, pairs), key)


def vectors(repo, claim):
    payload = repo.payload(claim["id"], claim["lease_token"])
    return [[1.0] + [0.0] * 1023 for d in payload["documents"] for _ in d["chunks"]]


def publish(repo, claim):
    return repo.publish(claim["id"], claim["lease_token"], vectors(repo, claim))


def row(pg_dsn, task_id):
    with psycopg.connect(pg_dsn) as conn:
        return conn.execute(
            "SELECT payload,result_generation_id,error_code "
            "FROM vka_queue.import_jobs WHERE task_id=%s",
            (task_id,),
        ).fetchone()


def expire(pg_dsn, task_id, column="lease_expires_at", seconds=-1):
    assert column in ("lease_expires_at", "deadline_at")
    with psycopg.connect(pg_dsn) as conn:
        conn.execute(
            f"UPDATE vka_queue.tasks SET {column}=clock_timestamp()+%s*interval '1 second' "
            "WHERE id=%s",
            (seconds, task_id),
        )


def assert_unpublished(repo, pg_dsn, task_id):
    assert repo.get_import("o", "s", task_id)["state"] == "running"
    with psycopg.connect(pg_dsn) as conn:
        for table in ("sources", "versions", "chunks", "generations", "profiles", "scopes"):
            assert conn.execute(f"SELECT count(*) FROM vka_vector.{table}").fetchone() == (0,)
        assert conn.execute(
            "SELECT count(*) FROM vka_queue.events WHERE task_id=%s", (task_id,)
        ).fetchone() == (2,)
    assert row(pg_dsn, task_id)[0] is not None and row(pg_dsn, task_id)[1] is None


def test_snapshot_idempotency_public_receipt_and_atomic_success(repo, pg_dsn, tmp_path):
    original = docs(tmp_path)
    first = repo.submit("o", "s", original, "one")
    assert repo.submit("o", "s", original, "one") == first
    (tmp_path / "a.txt").write_text("原文件后来被修改")
    claim = repo.claim_import("worker")
    assert repo.payload(claim["id"], claim["lease_token"])["documents"] == original
    result = publish(repo, claim)
    assert result["state"] == "succeeded" and result["result_current"]
    assert row(pg_dsn, first["task_id"])[0] is None
    assert repo.submit("o", "s", original, "one") == result
    with pytest.raises(ValueError, match="differs"):
        submit(repo, tmp_path, "one", {"a": "不同内容"})
    assert "normalized_text" not in str(result) and "lease_token" not in str(result)
    assert repo.get_import("other", "s", first["task_id"]) is None
    assert not repo.cancel_import("other", "s", first["task_id"])
    assert not repo.cancel_import("o", "s", first["task_id"])
    index = IndexRepository(pg_dsn)
    lease = index.acquire("o", "s", PROFILE)
    hits = index.search_leased("o", "s", lease["lease_token"], PROFILE, [1.0] + [0.0] * 1023)
    assert len(hits) == 1 and hits[0]["text"] == original[0]["normalized_text"]
    index.delete_source("o", "s", "a")
    assert not repo.get_import("o", "s", first["task_id"])["result_current"]


def test_noop_all_entrypoints_and_old_success_sql_are_fenced(repo, pg_dsn, tmp_path):
    task = submit(repo, tmp_path)
    noop = QueueRepository(pg_dsn)
    assert noop.claim("noop") is None
    assert noop.get(task["task_id"]) is None and noop.events(task["task_id"]) == []
    assert not noop.cancel(task["task_id"])
    claim = repo.claim_import("import")
    assert not noop.complete(claim["id"], claim["lease_token"])
    assert not noop.renew(claim["id"], claim["lease_token"])
    with pytest.raises(ValueError):
        noop.enqueue(claim["key"])
    with psycopg.connect(pg_dsn) as conn:
        with pytest.raises(psycopg.Error, match="not published"):
            conn.execute(
                "UPDATE vka_queue.tasks SET state='succeeded',lease_token=NULL,"
                "lease_expires_at=NULL,worker_id=NULL WHERE id=%s",
                (claim["id"],),
            )
    expire(pg_dsn, claim["id"])
    assert noop.recover_expired() == 0 and repo.recover_imports() == 1


def test_canonical_retry_and_complete_topic_update(repo, pg_dsn, tmp_path):
    d = docs(tmp_path, {"b": "次要资料", "a": "a\nb"})
    first = repo.submit("o", "s", d, "one")
    path = tmp_path / "a.txt"
    path.write_bytes(b"\xef\xbb\xbfa\r\nb")
    equivalent = load_documents(
        [dict(source_id=s, path=str(tmp_path / (s + ".txt"))) for s in ("a", "b")]
    )
    assert repo.submit("o", "s", equivalent, "one") == first
    publish(repo, repo.claim_import("worker"))
    with pytest.raises(ImportJobError, match="snapshot_stale"):
        submit(repo, tmp_path, "partial", {"a": "changed"})
    second = submit(repo, tmp_path, "two", {"a": "changed", "b": "次要资料"})
    result = publish(repo, repo.claim_import("worker"))
    assert result["result_index_revision"] == 2 and result["task_id"] == second["task_id"]
    assert not repo.get_import("o", "s", first["task_id"])["result_current"]
    IndexRepository(pg_dsn).delete_source("o", "s", "b")
    with pytest.raises(ImportJobError):
        submit(repo, tmp_path, "revive", {"a": "changed", "b": "次要资料"})


def test_pending_capacity_and_cancel_purge(repo, pg_dsn, tmp_path):
    ids = [submit(repo, tmp_path, str(i))["task_id"] for i in range(4)]
    with pytest.raises(ImportJobError, match="pending_limit"):
        submit(repo, tmp_path, "fifth")
    assert repo.cancel_import("o", "s", ids[0])
    assert repo.cancel_import("o", "s", ids[0])
    assert row(pg_dsn, ids[0]) == (None, None, "cancelled")
    assert submit(repo, tmp_path, "fifth")


@pytest.mark.parametrize("reason", ["cancel", "lease", "deadline", "delete", "other_publish"])
def test_late_publication_never_writes_facts(repo, pg_dsn, tmp_path, reason):
    task = submit(repo, tmp_path)
    claim = repo.claim_import("worker")
    encoded = vectors(repo, claim)
    if reason == "cancel":
        repo.cancel_import("o", "s", task["task_id"])
    elif reason in ("lease", "deadline"):
        expire(
            pg_dsn, task["task_id"], "deadline_at" if reason == "deadline" else "lease_expires_at"
        )
    elif reason == "delete":
        IndexRepository(pg_dsn).delete_source("o", "s", "a")
    else:
        submit(repo, tmp_path, "newer")
        publish(repo, repo.claim_import("other"))
    before = IndexRepository(pg_dsn).status("o", "s")
    with pytest.raises(ImportJobError):
        repo.publish(claim["id"], claim["lease_token"], encoded)
    assert IndexRepository(pg_dsn).status("o", "s") == before
    assert not repo.heartbeat(claim["id"], claim["lease_token"])
    if reason in ("delete", "other_publish"):
        assert row(pg_dsn, task["task_id"])[2] == "snapshot_stale"


@pytest.mark.parametrize(
    "fault", ["after_ingest", "after_activate", "event", "receipt", "commit", "expiry"]
)
def test_publication_fault_rolls_back_all_business_state(
    repo, pg_dsn, tmp_path, monkeypatch, fault
):
    task = submit(repo, tmp_path)
    claim = repo.claim_import("worker")
    encoded = vectors(repo, claim)
    if fault in ("after_ingest", "after_activate"):
        method = "ingest" if fault == "after_ingest" else "activate"
        original = getattr(import_jobs._BoundIndex, method)

        def fail(self, *args):
            original(self, *args)
            raise RuntimeError("injected")

        monkeypatch.setattr(import_jobs._BoundIndex, method, fail)
    elif fault in ("event", "receipt", "expiry"):
        method = "_event" if fault == "event" else "_public"
        original = getattr(repo, method)

        def fail(*args):
            result = original(*args)
            if fault == "expiry":
                args[0].execute("SELECT pg_sleep(0.7)")
                return result
            raise RuntimeError("injected")

        monkeypatch.setattr(repo, method, fail)
        if fault == "expiry":
            expire(pg_dsn, task["task_id"], seconds=0.4)
    else:
        with psycopg.connect(pg_dsn) as conn:
            conn.execute(
                "CREATE FUNCTION vka_queue.commit_fail() RETURNS trigger LANGUAGE plpgsql "
                "AS $$ BEGIN RAISE EXCEPTION 'commit failure'; END $$"
            )
            conn.execute(
                "CREATE CONSTRAINT TRIGGER commit_fail AFTER UPDATE ON vka_queue.tasks "
                "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
                "EXECUTE FUNCTION vka_queue.commit_fail()"
            )
    with pytest.raises((RuntimeError, QueueError)):
        repo.publish(claim["id"], claim["lease_token"], encoded)
    monkeypatch.undo()
    assert_unpublished(repo, pg_dsn, task["task_id"])


@pytest.mark.parametrize("lock", ["scope", "row"])
def test_lock_wait_expiring_lease_rechecks_after_lock(repo, pg_dsn, tmp_path, lock):
    task = submit(repo, tmp_path)
    claim = repo.claim_import("worker")
    encoded = vectors(repo, claim)
    expire(pg_dsn, task["task_id"], seconds=0.4)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with psycopg.connect(pg_dsn) as conn:
            if lock == "scope":
                IndexRepository._lock_scope(conn, "o", "s")
            else:
                conn.execute(
                    "SELECT id FROM vka_queue.tasks WHERE id=%s FOR UPDATE", (task["task_id"],)
                )
            running = pool.submit(repo.publish, claim["id"], claim["lease_token"], encoded)
            time.sleep(0.7)
        with pytest.raises(ImportJobError, match="lease_lost"):
            running.result(timeout=2)
    assert_unpublished(repo, pg_dsn, task["task_id"])


def test_retry_tokens_and_terminal_payload_cleanup(repo, pg_dsn, tmp_path):
    task = submit(repo, tmp_path)
    first = None
    for attempt in range(1, 4):
        claim = repo.claim_import("w")
        assert claim["attempts"] == attempt
        first = first or claim
        if attempt > 1:
            assert not repo.fail_import(first["id"], first["lease_token"], "encoding_failed")
        expire(pg_dsn, claim["id"])
        assert repo.recover_expired(kind="txt_import", retry_delay_seconds=0) == 1
    assert repo.get_import("o", "s", task["task_id"])["state"] == "failed"
    assert row(pg_dsn, task["task_id"]) == (None, None, "retry_exhausted")


def test_upgrade_preserves_queue_001_and_noop_data(pg_dsn, tmp_path, monkeypatch):
    old = files("vka_core").joinpath("sql/001_queue.sql").read_bytes()
    resources = tmp_path / "resources" / "sql"
    resources.mkdir(parents=True)
    (resources / "001_queue.sql").write_bytes(old)
    q = QueueRepository(pg_dsn)
    with monkeypatch.context() as patch:
        patch.setattr(queue, "files", lambda _: resources.parent)
        q.migrate()
        task = q.enqueue("legacy")
    ImportRepository(pg_dsn).migrate()
    assert q.get(task["id"])["state"] == "queued"
    assert q.complete(task["id"], q.claim("worker")["lease_token"])
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute(
            "SELECT checksum FROM vka_queue.migrations WHERE version='001_queue.sql'"
        ).fetchone() == (sha256(old).hexdigest(),)


@pytest.mark.parametrize("phase", ["scope_wait", "after_result"])
def test_stop_fences_publication_transaction(repo, pg_dsn, tmp_path, monkeypatch, phase):
    task = submit(repo, tmp_path)
    claim = repo.claim_import("worker")
    encoded = vectors(repo, claim)
    stop = Event()
    if phase == "after_result":
        original = repo._public

        def stopped(*args):
            result = original(*args)
            stop.set()
            return result

        monkeypatch.setattr(repo, "_public", stopped)
        with pytest.raises(ImportJobError, match="stopped"):
            repo.publish(claim["id"], claim["lease_token"], encoded, stop=stop)
        monkeypatch.undo()
    else:
        with ThreadPoolExecutor(max_workers=1) as pool:
            with psycopg.connect(pg_dsn) as conn:
                IndexRepository._lock_scope(conn, "o", "s")
                pending = pool.submit(
                    repo.publish, claim["id"], claim["lease_token"], encoded, stop=stop
                )
                deadline = time.monotonic() + 1
                with psycopg.connect(pg_dsn, autocommit=True) as observer:
                    while time.monotonic() < deadline:
                        waiting = observer.execute(
                            "SELECT EXISTS(SELECT 1 FROM pg_stat_activity "
                            "WHERE datname=current_database() AND wait_event='advisory')"
                        ).fetchone()[0]
                        if waiting:
                            break
                        time.sleep(0.01)
                    assert waiting
                stop.set()
            with pytest.raises(ImportJobError, match="stopped"):
                pending.result(3)
    assert_unpublished(repo, pg_dsn, task["task_id"])

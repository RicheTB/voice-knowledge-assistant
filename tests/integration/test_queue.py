"""Real PostgreSQL tests; isolated migrated database fixtures belong to the harness."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
import pytest
from vka_core.queue import QueueError


def expire(pg_dsn, task_id, column="lease_expires_at"):
    assert column in ("lease_expires_at", "deadline_at")
    with psycopg.connect(pg_dsn) as conn:
        conn.execute(
            f"UPDATE vka_queue.tasks SET {column}=clock_timestamp()-interval '1 second' "
            "WHERE id=%s",
            (task_id,),
        )


def test_migration_and_concurrent_idempotency(queue_repo):
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _: queue_repo.migrate(), range(8)))
        tasks = list(pool.map(lambda _: queue_repo.enqueue("same"), range(24)))
    assert len({t["id"] for t in tasks}) == 1
    assert len(queue_repo.events(tasks[0]["id"])) == 1
    with pytest.raises(ValueError):
        queue_repo.enqueue("same", max_attempts=2)
    with pytest.raises(ValueError):
        queue_repo.enqueue("same", deadline_seconds=2)


def test_parallel_claim_complete(queue_repo):
    ids = {queue_repo.enqueue(str(i))["id"] for i in range(20)}
    with ThreadPoolExecutor(max_workers=8) as pool:
        claims = list(pool.map(lambda i: queue_repo.claim(str(i)), range(28)))
    claims = [t for t in claims if t]
    assert {t["id"] for t in claims} == ids
    assert len(claims) == 20
    assert len({t["lease_token"] for t in claims}) == 20
    for task in claims:
        assert task["attempts"] == 1
        assert queue_repo.complete(task["id"], task["lease_token"])
        assert queue_repo.get(task["id"])["state"] == "succeeded"
        assert [e["state"] for e in queue_repo.events(task["id"])] == [
            "queued",
            "running",
            "succeeded",
        ]
        before = queue_repo.events(task["id"])
        assert not queue_repo.complete(task["id"], task["lease_token"])
        assert not queue_repo.cancel(task["id"])
        assert queue_repo.events(task["id"]) == before


def test_skip_locked(queue_repo, pg_dsn):
    first = queue_repo.enqueue("locked")
    second = queue_repo.enqueue("unlocked")
    with psycopg.connect(pg_dsn) as conn:
        conn.execute("SELECT id FROM vka_queue.tasks WHERE id=%s FOR UPDATE", (first["id"],))
        assert queue_repo.claim("worker")["id"] == second["id"]
    assert queue_repo.claim("worker")["id"] == first["id"]


def test_token_expiry_retry_and_exhaustion(queue_repo, pg_dsn):
    task = queue_repo.enqueue("retry", max_attempts=2)
    old = queue_repo.claim("first")
    assert not queue_repo.complete(task["id"], uuid4())
    expire(pg_dsn, task["id"])
    assert not queue_repo.complete(task["id"], old["lease_token"])
    assert not queue_repo.renew(task["id"], old["lease_token"])
    assert queue_repo.recover_expired(retry_delay_seconds=0) == 1
    new = queue_repo.claim("second")
    assert new["lease_token"] != old["lease_token"]
    assert new["attempts"] == 2
    assert not queue_repo.complete(task["id"], old["lease_token"])
    assert not queue_repo.renew(task["id"], old["lease_token"])
    expire(pg_dsn, task["id"])
    assert queue_repo.recover_expired() == 1
    assert queue_repo.get(task["id"])["state"] == "failed"
    assert queue_repo.claim("third") is None
    assert queue_repo.recover_expired() == 0
    assert [e["state"] for e in queue_repo.events(task["id"])] == [
        "queued",
        "running",
        "queued",
        "running",
        "failed",
    ]


@pytest.mark.parametrize("running", [False, True])
def test_cancel(queue_repo, running):
    task = queue_repo.enqueue("cancel")
    claim = queue_repo.claim("worker") if running else None
    assert queue_repo.cancel(task["id"])
    count = len(queue_repo.events(task["id"]))
    assert queue_repo.cancel(task["id"])
    assert len(queue_repo.events(task["id"])) == count
    assert queue_repo.get(task["id"])["lease_token"] is None
    if claim:
        assert not queue_repo.complete(task["id"], claim["lease_token"])
        assert not queue_repo.renew(task["id"], claim["lease_token"])
    assert queue_repo.recover_expired() == 0
    assert queue_repo.claim("worker") is None


@pytest.mark.parametrize("running", [False, True])
def test_deadline(queue_repo, pg_dsn, running):
    task = queue_repo.enqueue("deadline")
    claim = queue_repo.claim("worker") if running else None
    expire(pg_dsn, task["id"], "deadline_at")
    if claim:
        assert not queue_repo.complete(task["id"], claim["lease_token"])
        assert not queue_repo.renew(task["id"], claim["lease_token"])
    assert queue_repo.claim("worker") is None
    assert queue_repo.recover_expired() == 1
    assert queue_repo.get(task["id"])["state"] == "failed"


def test_bounded_recovery_delay_and_locked_rows(queue_repo, pg_dsn):
    tasks = [queue_repo.enqueue(str(i)) for i in range(3)]
    for _ in tasks:
        queue_repo.claim("worker")
    for task in tasks:
        expire(pg_dsn, task["id"])
    with psycopg.connect(pg_dsn) as conn:
        conn.execute("SELECT id FROM vka_queue.tasks WHERE id=%s FOR UPDATE", (tasks[0]["id"],))
        assert queue_repo.recover_expired(limit=1, retry_delay_seconds=60) == 1
        assert queue_repo.recover_expired(limit=1, retry_delay_seconds=60) == 1
        assert queue_repo.recover_expired(limit=1) == 0
    assert queue_repo.claim("worker") is None
    assert queue_repo.recover_expired() == 1


@pytest.mark.parametrize(
    "operation", ["enqueue", "claim", "complete", "renew", "cancel", "recover"]
)
def test_event_failure_rolls_back(queue_repo, pg_dsn, operation):
    task = queue_repo.enqueue("rollback")
    claim = None
    if operation in ("complete", "renew", "recover"):
        claim = queue_repo.claim("worker")
    if operation == "recover":
        expire(pg_dsn, task["id"])
    before = queue_repo.get(task["id"])
    events = queue_repo.events(task["id"])
    with psycopg.connect(pg_dsn) as conn:
        conn.execute(
            "CREATE FUNCTION vka_queue.reject_event() RETURNS trigger LANGUAGE plpgsql "
            "AS $$ BEGIN RAISE EXCEPTION 'injected'; END $$"
        )
        conn.execute(
            "CREATE TRIGGER reject_event BEFORE INSERT ON vka_queue.events "
            "FOR EACH ROW EXECUTE FUNCTION vka_queue.reject_event()"
        )
    try:
        with pytest.raises(QueueError, match="queue database operation failed"):
            if operation == "enqueue":
                queue_repo.enqueue("new")
            elif operation == "claim":
                queue_repo.claim("worker")
            elif operation == "complete":
                queue_repo.complete(task["id"], claim["lease_token"])
            elif operation == "renew":
                queue_repo.renew(task["id"], claim["lease_token"])
            elif operation == "cancel":
                queue_repo.cancel(task["id"])
            else:
                queue_repo.recover_expired()
    finally:
        with psycopg.connect(pg_dsn) as conn:
            conn.execute("DROP TRIGGER reject_event ON vka_queue.events")
            conn.execute("DROP FUNCTION vka_queue.reject_event()")
    assert queue_repo.get(task["id"]) == before
    assert queue_repo.events(task["id"]) == events
    if operation == "enqueue":
        with psycopg.connect(pg_dsn) as conn:
            assert (
                conn.execute("SELECT count(*) FROM vka_queue.tasks WHERE key='new'").fetchone()[0]
                == 0
            )


def test_migration_checksum_conflict(queue_repo, pg_dsn):
    with psycopg.connect(pg_dsn) as conn:
        conn.execute("UPDATE vka_queue.migrations SET checksum='wrong'")
    with pytest.raises(QueueError, match="checksum"):
        queue_repo.migrate()


def test_boundaries(queue_repo):
    assert queue_repo.enqueue("x" * 128, max_attempts=1, deadline_seconds=1)
    assert queue_repo.get(uuid4()) is None
    assert queue_repo.events(uuid4()) == []
    assert not queue_repo.cancel(uuid4())
    for key in ("", "x" * 129, None, 3):
        with pytest.raises(ValueError):
            queue_repo.enqueue(key)
    for invalid in (0, -1, True, 1.5, "3", None, 2**31):
        for name in ("max_attempts", "deadline_seconds"):
            with pytest.raises(ValueError):
                queue_repo.enqueue("invalid", **{name: invalid})
        with pytest.raises(ValueError):
            queue_repo.claim("worker", invalid)
        with pytest.raises(ValueError):
            queue_repo.renew(uuid4(), uuid4(), invalid)
        with pytest.raises(ValueError):
            queue_repo.recover_expired(limit=invalid)
    for invalid in (-1, True, 1.5, None, 2**31):
        with pytest.raises(ValueError):
            queue_repo.recover_expired(retry_delay_seconds=invalid)
    with pytest.raises(ValueError):
        queue_repo.recover_expired(limit=101)
    for worker in ("", "x" * 129, None):
        with pytest.raises(ValueError):
            queue_repo.claim(worker)


def test_migration_unknown_version(queue_repo, pg_dsn):
    with psycopg.connect(pg_dsn) as conn:
        conn.execute("INSERT INTO vka_queue.migrations VALUES ('future.sql', 'future')")
    with pytest.raises(QueueError, match="unknown"):
        queue_repo.migrate()


def test_migration_unrelated_schema(queue_repo, pg_dsn):
    with psycopg.connect(pg_dsn) as conn:
        conn.execute("ALTER SCHEMA vka_queue RENAME TO original_queue")
        conn.execute("CREATE SCHEMA vka_queue")
    with pytest.raises(QueueError, match="database operation failed"):
        queue_repo.migrate()
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute("SELECT to_regclass('vka_queue.tasks')").fetchone()[0] is None


def test_cancel_recovered_task(queue_repo, pg_dsn):
    task = queue_repo.enqueue("cancel-retry")
    claim = queue_repo.claim("first")
    expire(pg_dsn, task["id"])
    assert queue_repo.recover_expired(retry_delay_seconds=0) == 1
    assert queue_repo.cancel(task["id"])
    assert queue_repo.claim("second") is None
    assert not queue_repo.complete(task["id"], claim["lease_token"])
    assert queue_repo.get(task["id"])["state"] == "cancelled"


def test_renew_current_token(queue_repo):
    task = queue_repo.enqueue("renew")
    claim = queue_repo.claim("worker", lease_seconds=1)
    assert queue_repo.renew(task["id"], claim["lease_token"], lease_seconds=30)
    renewed = queue_repo.get(task["id"])
    assert renewed["lease_token"] == claim["lease_token"]
    assert renewed["lease_expires_at"] > claim["lease_expires_at"]
    assert queue_repo.complete(task["id"], claim["lease_token"])


@pytest.mark.parametrize(
    ("parameter", "invalid"),
    [("max_attempts", 11), ("deadline_seconds", 86401)],
)
def test_enqueue_upper_bounds(queue_repo, parameter, invalid):
    with pytest.raises(ValueError):
        queue_repo.enqueue("out-of-bounds", **{parameter: invalid})


def test_lease_and_retry_upper_bounds(queue_repo):
    with pytest.raises(ValueError):
        queue_repo.claim("worker", lease_seconds=301)
    with pytest.raises(ValueError):
        queue_repo.renew(uuid4(), uuid4(), lease_seconds=301)
    with pytest.raises(ValueError):
        queue_repo.recover_expired(retry_delay_seconds=61)


def test_maximum_valid_parameters(queue_repo):
    task = queue_repo.enqueue("maximum", max_attempts=10, deadline_seconds=86400)
    assert task["max_attempts"] == 10
    assert task["deadline_seconds"] == 86400
    claim = queue_repo.claim("worker", lease_seconds=300)
    assert queue_repo.renew(task["id"], claim["lease_token"], lease_seconds=300)
    assert queue_repo.recover_expired(retry_delay_seconds=60) == 0

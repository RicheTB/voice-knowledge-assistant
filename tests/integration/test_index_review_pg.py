"""Independent expiry probes by Mencius (gpt-6-astra).

Author: 01a1a620-0bfe-73f0-9121-0d477c47434f.
Codex integrated the five probes with the shared scratch pg_dsn fixture;
original run evidence lives in evals/index-lifecycle-v1/independent-expiry.json.
"""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from hashlib import sha256

import psycopg
import pytest
from psycopg import sql
from vka_core.index_lifecycle import IndexRepository
from vka_core.vector_store import VectorError, VectorProfile

OBSERVATIONS = []


def require(value, message):
    if not value:
        raise AssertionError(message)


@pytest.fixture
def scratch(pg_dsn):
    return pg_dsn


class ObservedRepository(IndexRepository):
    lease_checks = 0
    visible_queries = 0
    slow = False

    def _lease(self, *args, **kwargs):
        self.lease_checks += 1
        return super()._lease(*args, **kwargs)

    def _visible_query(self, table, scored=False):
        self.visible_queries += 1
        query = super()._visible_query(table, scored)
        if self.slow:
            return (
                sql.SQL("WITH review_delay AS MATERIALIZED (SELECT pg_sleep(1.25)) ")
                + query
                + sql.SQL("AND EXISTS (SELECT 1 FROM review_delay) ")
            )
        return query


def prepared(dsn):
    repo = ObservedRepository(dsn)
    repo.migrate()
    vector = [1.0] + [0.0] * 1023
    body = "独立复核合成资料"
    doc = dict(
        source_id="s",
        normalized_text=body,
        version_sha256=sha256(body.encode()).hexdigest(),
        chunker_id="review",
        chunks=[dict(key="c", ordinal=0, start=0, end=len(body), text=body, vector=vector)],
    )
    profile = VectorProfile(
        profile_id="p",
        model_revision="review-only",
        assets_sha256="a" * 64,
        preprocessing="synthetic",
    )
    generation = repo.ingest("o", "s", profile, [doc], "first")
    repo.activate("o", "s", generation["generation_id"], "p", 0)
    lease = repo.acquire("o", "s", "p", 60)
    hits = repo.search_leased("o", "s", lease["lease_token"], "p", vector)
    require(len(hits) == 1, "baseline query did not yield evidence")
    repo.release("o", "s", lease["lease_token"])
    repo.lease_checks = repo.visible_queries = 0
    return repo, vector, [hits[0]["chunk_id"]]


def operation(repo, name, lease, vector, chunks):
    if name == "search":
        return repo.search_leased("o", "s", lease["lease_token"], "p", vector)
    if name == "resolve":
        return repo.resolve_leased("o", "s", lease["lease_token"], "p", chunks)
    return repo.renew("o", "s", lease["lease_token"], 60)


def wait_event(observer, event, future):
    until = time.monotonic() + 0.8
    while time.monotonic() < until:
        found = observer.execute(
            "SELECT pid,wait_event,query FROM pg_stat_activity "
            "WHERE datname=current_database() AND pid<>pg_backend_pid() AND wait_event=%s",
            (event,),
        ).fetchone()
        if found:
            return dict(pid=found[0], wait_event=found[1], query=found[2])
        require(not future.done(), "operation finished before expected DB wait")
        time.sleep(0.01)
    raise AssertionError("DB wait event not observed: " + event)


@pytest.mark.parametrize("name", ["search", "resolve", "renew"])
def test_expiry_while_waiting_for_scope_lock(scratch, name):
    repo, vector, chunks = prepared(scratch)
    lease = repo.acquire("o", "s", "p", 1)
    with psycopg.connect(scratch, autocommit=True) as observer:
        with ThreadPoolExecutor(max_workers=1) as pool:
            with psycopg.connect(scratch) as blocker:
                repo._lock_scope(blocker, "o", "s")
                start = time.monotonic()
                future = pool.submit(operation, repo, name, lease, vector, chunks)
                observed = wait_event(observer, "advisory", future)
                while not observer.execute(
                    "SELECT clock_timestamp() > %s::timestamptz", (lease["expires_at"],)
                ).fetchone()[0]:
                    require(time.monotonic() - start < 1.6, "expiry wait exceeded budget")
                    time.sleep(0.01)
            with pytest.raises(VectorError, match="expired") as error:
                future.result(timeout=2)
            elapsed = time.monotonic() - start
        require(repo.visible_queries == 0, "expired waiter queried content")
        stored = observer.execute(
            "SELECT expires_at FROM vka_vector.reader_leases WHERE lease_token=%s",
            (lease["lease_token"],),
        ).fetchone()[0]
        require(stored == datetime.fromisoformat(lease["expires_at"]), "expired lease was renewed")
        OBSERVATIONS.append(
            dict(
                case="lock_wait_" + name,
                event=observed,
                seconds=elapsed,
                visible_queries=repo.visible_queries,
                error=str(error.value),
                expired_lease_unchanged=True,
                stored_expires_at=stored.isoformat(),
                receipt_expires_at=lease["expires_at"],
            )
        )


@pytest.mark.parametrize("name", ["search", "resolve"])
def test_expiry_during_actual_database_query(scratch, name):
    repo, vector, chunks = prepared(scratch)
    lease = repo.acquire("o", "s", "p", 1)
    repo.slow = True
    with psycopg.connect(scratch, autocommit=True) as observer:
        with ThreadPoolExecutor(max_workers=1) as pool:
            start = time.monotonic()
            future = pool.submit(operation, repo, name, lease, vector, chunks)
            observed = wait_event(observer, "PgSleep", future)
            with pytest.raises(VectorError, match="expired") as error:
                future.result(timeout=4)
            elapsed = time.monotonic() - start
    require(elapsed >= 1.2, "database delay did not run")
    require(repo.visible_queries == 1 and repo.lease_checks == 2, "missing post-query check")
    OBSERVATIONS.append(
        dict(
            case="sql_slow_" + name,
            event=observed,
            seconds=elapsed,
            lease_checks=repo.lease_checks,
            visible_queries=repo.visible_queries,
            error=str(error.value),
            content_not_returned=True,
        )
    )

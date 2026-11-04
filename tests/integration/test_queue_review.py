"""Mendel independent review regressions; persisted/adapted by coordinating Codex.

DEV-002 review agent 01a1a55b-3814-7071-b4a7-301c6a9dc115 authored the checks.
Original temporary fixture imports replaced by repository fixtures for handoff.
"""

import os
import selectors
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.conninfo import make_conninfo
from vka_core.queue import QueueError


def test_expiry_during_row_lock(queue_repo, pg_dsn):
    task = queue_repo.enqueue("wait-expiry")
    claim = queue_repo.claim("worker", lease_seconds=1)
    with ThreadPoolExecutor(1) as pool:
        with psycopg.connect(pg_dsn) as conn:
            conn.execute("SELECT id FROM vka_queue.tasks WHERE id=%s FOR UPDATE", (task["id"],))
            pending = pool.submit(queue_repo.complete, task["id"], claim["lease_token"])
            time.sleep(1.2)
        assert pending.result() is False
    assert len(queue_repo.events(task["id"])) == 2


def test_cancel_complete_race(queue_repo):
    with ThreadPoolExecutor(2) as pool:
        for i in range(20):
            task = queue_repo.enqueue("race-" + str(i))
            claim = queue_repo.claim("worker")
            a = pool.submit(queue_repo.complete, task["id"], claim["lease_token"])
            b = pool.submit(queue_repo.cancel, task["id"])
            assert sum([a.result(), b.result()]) == 1
            assert queue_repo.get(task["id"])["state"] in ("succeeded", "cancelled")
            assert len(queue_repo.events(task["id"])) == 3


def test_database_error_redaction_and_lock_timeout(queue_repo, pg_dsn):
    task = queue_repo.enqueue("lock-timeout")
    claim = queue_repo.claim("worker")
    with psycopg.connect(pg_dsn) as conn:
        conn.execute("SELECT id FROM vka_queue.tasks WHERE id=%s FOR UPDATE", (task["id"],))
        before = time.monotonic()
        try:
            queue_repo.complete(task["id"], claim["lease_token"])
        except QueueError as exc:
            assert str(exc) == "queue database operation failed"
        else:
            assert False
        assert 1.5 < time.monotonic() - before < 4
    assert queue_repo.get(task["id"])["state"] == "running"


def test_worker_sigterm_during_db_wait(queue_repo, pg_dsn, tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("VKA_", "PG"))}
    application_name = "stop-test-" + uuid4().hex
    env["VKA_DATABASE_URL"] = make_conninfo(pg_dsn, application_name=application_name)
    env.pop("PYTHONPATH", None)
    with psycopg.connect(pg_dsn) as conn:
        conn.execute("LOCK TABLE vka_queue.tasks IN ACCESS EXCLUSIVE MODE")
        process = subprocess.Popen(
            [str(Path(sys.executable).parent / "vka-worker"), "--queue"],
            cwd=tmp_path,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stderr, selectors.EVENT_READ)
                assert selector.select(5), "Worker did not report startup"
                assert "started mode=noop_queue" in process.stderr.readline()
            # Startup alone does not prove the Worker entered a blocked DB operation.
            with psycopg.connect(pg_dsn, autocommit=True) as probe:
                deadline = time.monotonic() + 5
                while not probe.execute(
                    "SELECT 1 FROM pg_stat_activity WHERE application_name=%s "
                    "AND datname=current_database() AND wait_event_type='Lock'",
                    (application_name,),
                ).fetchone():
                    assert process.poll() is None, "Worker exited before observed lock wait"
                    assert time.monotonic() < deadline, "Worker never waited for the DB lock"
                    time.sleep(0.02)
            started = time.monotonic()
            process.send_signal(signal.SIGTERM)
            out, err = process.communicate(timeout=8)
            assert process.returncode in (0, 2)
            assert time.monotonic() - started < 6
            assert "Traceback" not in err and pg_dsn not in out + err
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()

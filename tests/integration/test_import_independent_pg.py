# Author: Avicenna / DEV007 independent review.
# Place under tests/integration to reuse the repository private-cluster pg_dsn fixture.
# Uses synthetic text/vectors or a tiny sleeping child; never loads a real model.
import logging
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import psycopg
from vka_core import local_encoding
from vka_core.import_jobs import ImportJobError, ImportRepository, load_documents
from vka_core.index_lifecycle import IndexRepository
from vka_worker import main as worker


def prepare(dsn, tmp_path):
    repo = ImportRepository(dsn)
    repo.migrate()
    path = tmp_path / "a.txt"
    path.write_text("独立合成测试资料。")
    documents = load_documents([dict(source_id="a", path=str(path))])
    return repo, documents


def test_stop_during_publish_scope_wait_must_not_commit(pg_dsn, tmp_path, monkeypatch):
    repo, documents = prepare(pg_dsn, tmp_path)
    task = repo.submit("o", "s", documents, "stop-race")
    stop = threading.Event()
    entered, held = threading.Event(), threading.Event()
    original = repo.publish

    def publication(*args, **kwargs):
        entered.set()
        assert held.wait(3)
        return original(*args, **kwargs)

    monkeypatch.setattr(repo, "publish", publication)
    monkeypatch.setattr(local_encoding, "encode_vectors", lambda *args: [[1.0] + [0.0] * 1023])

    def blocker():
        assert entered.wait(3)
        with psycopg.connect(pg_dsn) as lock:
            IndexRepository._lock_scope(lock, "o", "s")
            held.set()
            with psycopg.connect(pg_dsn, autocommit=True) as observer:
                until = time.monotonic() + 1.5
                waiting = False
                while time.monotonic() < until:
                    waiting = observer.execute(
                        "SELECT EXISTS(SELECT 1 FROM pg_stat_activity "
                        "WHERE datname=current_database() AND wait_event='advisory')"
                    ).fetchone()[0]
                    if waiting:
                        break
                    time.sleep(0.01)
                assert waiting, "publish must actually wait for scope lock"
            stop.set()

    with ThreadPoolExecutor(max_workers=1) as pool:
        held_future = pool.submit(blocker)
        code = None
        try:
            code = worker._poll_imports(
                repo,
                SimpleNamespace(model_root=Path("unused"), assets=Path("unused")),
                "review",
                stop,
                logging.getLogger("review"),
            )
        except ImportJobError as exc:
            assert exc.code == "stopped"
        held_future.result(3)
    result = repo.get_import("o", "s", task["task_id"])
    assert result["state"] != "succeeded", (
        f"stop was set while publish waited, but code={code}, state={result['state']}"
    )


def test_capacity_vector_error_must_be_static_worker_exit(pg_dsn, tmp_path, monkeypatch):
    repo, documents = prepare(pg_dsn, tmp_path)
    vector = [[1.0] + [0.0] * 1023]
    for i in range(8):
        repo.submit("o", "s", documents, str(i))
        claim = repo.claim_import("preparer")
        repo.publish(claim["id"], claim["lease_token"], vector)
    ninth = repo.submit("o", "s", documents, "ninth")
    monkeypatch.setenv("VKA_DATABASE_URL", pg_dsn)
    monkeypatch.setattr(local_encoding, "encode_vectors", lambda *args: vector)
    assert worker.main(["--imports", "--once", "--model-root", "unused", "--assets", "unused"]) == 2
    state = repo.get_import("o", "s", ninth["task_id"])
    assert state["state"] == "failed" and state["error_code"] == "index_failed"
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute(
            "SELECT payload FROM vka_queue.import_jobs WHERE task_id=%s", (ninth["task_id"],)
        ).fetchone() == (None,)
        assert conn.execute("SELECT count(*) FROM vka_vector.generations").fetchone() == (8,)


def test_blocked_heartbeat_cannot_keep_child_alive_past_wall(monkeypatch):
    original_start = local_encoding._start_child
    children = []
    entered, release = threading.Event(), threading.Event()
    stop = threading.Event()
    calls = 0

    def start(command):
        child = original_start(command)
        children.append(child)
        return child

    def heartbeat():
        nonlocal calls
        calls += 1
        if calls == 2:
            entered.set()
            assert release.wait(3)
        return True

    monkeypatch.setattr(local_encoding, "_start_child", start)
    monkeypatch.setattr(
        local_encoding,
        "_child_command",
        lambda *args: [sys.executable, "-c", "import time; time.sleep(60)"],
    )
    monkeypatch.setattr(local_encoding, "HEARTBEAT_SECONDS", 0.03)

    def encode():
        try:
            local_encoding.encode_vectors(
                ["合成"], Path("unused"), Path("unused"), heartbeat, stop, wall_seconds=0.2
            )
        except local_encoding.EncodingError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(encode)
        try:
            assert entered.wait(2)
            time.sleep(0.4)
            stop.set()
            alive_after_deadline = children[0].poll() is None
        finally:
            release.set()
        code = future.result(3)
    assert all(c.poll() is not None for c in children)
    assert not alive_after_deadline, (
        "child remained alive >0.4s into blocked heartbeat despite 0.2s wall budget; "
        f"eventual code={code}"
    )

"""Franklin independent no-PG/no-model harness faults; integrated by main."""

import importlib
import os
import signal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from vka_api.main import create_app
from vka_core.config import Settings

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def isolate(monkeypatch, tmp_path):
    for name in tuple(os.environ):
        if name.upper().startswith(("VKA_", "PG")):
            monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)


def test_pg_queue_child_preserves_callers_signal_mask(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(REPO / "scripts"))
    harness = importlib.import_module("test_pg_queue")
    mask_report = tmp_path / "child-signal-mask.txt"
    code = (
        "import pathlib,signal,sys; "
        "pathlib.Path(sys.argv[1]).write_text("
        "str(signal.SIGUSR1 in signal.pthread_sigmask(signal.SIG_BLOCK, set())))"
    )
    old_mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGUSR1})
    try:
        returncode = harness._run_pytest(
            [harness.sys.executable, "-c", code, str(mask_report)],
            cwd=REPO,
            env=os.environ.copy(),
            timeout=10,
        )
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, old_mask)
    assert returncode == 0
    assert mask_report.read_text() == "True"


def test_pg_queue_runner_hands_off_signal_after_child_exit(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "scripts"))
    harness = importlib.import_module("test_pg_queue")
    original_group_check = harness._process_group_exists
    delivered = False

    def signal_at_handoff(pgid):
        nonlocal delivered
        if not delivered:
            delivered = True
            os.kill(os.getpid(), signal.SIGTERM)
        return original_group_check(pgid)

    monkeypatch.setattr(harness, "_process_group_exists", signal_at_handoff)
    with pytest.raises(harness.HarnessTerminated):
        harness._run_pytest(
            [harness.sys.executable, "-c", "pass"],
            cwd=REPO,
            env=os.environ.copy(),
            timeout=10,
        )
    assert delivered


def test_pg_queue_runner_honors_cancel_already_seen_by_main(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "scripts"))
    harness = importlib.import_module("test_pg_queue")
    monkeypatch.setattr(harness, "_MAIN_SIGNAL_REQUESTS", [signal.SIGTERM])

    def unexpected_launch(*_args, **_kwargs):
        pytest.fail("runner launched pytest after main had recorded SIGTERM")

    monkeypatch.setattr(harness.subprocess, "Popen", unexpected_launch)
    with pytest.raises(harness.HarnessTerminated):
        harness._run_pytest(
            [harness.sys.executable, "-c", "pass"],
            cwd=REPO,
            env=os.environ.copy(),
            timeout=10,
        )


def test_pg_queue_main_stops_owned_pg_after_signal_during_handoff(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "scripts"))
    harness = importlib.import_module("test_pg_queue")
    original_mask = signal.pthread_sigmask
    blocked_calls = 0
    delivered = False
    stopped = []

    def signal_during_handoff(how, mask):
        nonlocal blocked_calls, delivered
        result = original_mask(how, mask)
        if how == signal.SIG_BLOCK:
            blocked_calls += 1
            if blocked_calls == 2:
                delivered = True
                os.kill(os.getpid(), signal.SIGTERM)
        return result

    def simulated_main():
        try:
            harness._run_pytest(
                [harness.sys.executable, "-c", "pass"],
                cwd=REPO,
                env=os.environ.copy(),
                timeout=10,
            )
            harness._check_main_signal()
            return 0
        finally:
            stopped.append("owned-postgres-stopped")

    monkeypatch.setattr(harness.signal, "pthread_sigmask", signal_during_handoff)
    monkeypatch.setattr(harness, "_run_main", simulated_main)
    assert harness.main() == 143
    assert delivered
    assert stopped == ["owned-postgres-stopped"]


def test_pg_queue_main_does_not_lose_signal_at_final_handler_handoff(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "scripts"))
    harness = importlib.import_module("test_pg_queue")
    original_mask = signal.pthread_sigmask
    previous_deliveries = []
    previous_term_handler = signal.signal(
        signal.SIGTERM,
        lambda signum, _frame: previous_deliveries.append(signum),
    )
    delivered = False

    def signal_during_final_handoff(how, mask):
        nonlocal delivered
        result = original_mask(how, mask)
        if how == signal.SIG_BLOCK and not delivered:
            delivered = True
            os.kill(os.getpid(), signal.SIGTERM)
        return result

    monkeypatch.setattr(harness.signal, "pthread_sigmask", signal_during_final_handoff)
    monkeypatch.setattr(harness, "_run_main", lambda: 0)
    try:
        assert harness.main() == 143
    finally:
        signal.signal(signal.SIGTERM, previous_term_handler)
    assert delivered
    assert previous_deliveries == []


def test_framework_405_retains_allow_header():
    import asyncio

    token = "synthetic_review_token_0123456789"

    async def scenario():
        app = create_app(
            Settings(
                _env_file=None,
                api_imports_enabled=True,
                api_token=token,
                database_url="host=/private/tmp/unused user=test dbname=test",
            )
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 123)),
            base_url="http://127.0.0.1:8000",
        ) as client:
            r = await client.delete(
                "/v1/topics/t/imports", headers={"Authorization": "Bearer " + token}
            )
            assert r.status_code == 405
            assert r.json() == {"error": {"code": "method_not_allowed"}}
            assert r.headers.get("allow"), dict(r.headers)

    asyncio.run(scenario())


@pytest.mark.parametrize("stage", ["prepare", "after_restart"])
def test_smoke_failure_preserves_report_before_cluster_cleanup(monkeypatch, tmp_path, stage):
    # ALL process execution and queue calls are replaced. The harness only creates
    # and removes its own scratch directory; no postgres, sockets or model is run.
    monkeypatch.syspath_prepend(str(REPO / "scripts"))
    harness = importlib.import_module("test_pg_queue")
    smoke = importlib.import_module("http_import_smoke")
    import vka_core.queue as queue

    report = tmp_path / "failure.json"
    monkeypatch.setattr(
        harness.sys,
        "argv",
        [
            "test_pg_queue.py",
            "--import-smoke-only",
            "--http-import-report",
            str(report),
            "--model-root",
            str(tmp_path / "no-model"),
            "--assets",
            str(tmp_path / "no-assets"),
        ],
    )
    monkeypatch.setattr(harness.shutil, "which", lambda name: "/private/tmp/fake-" + name)
    monkeypatch.setattr(
        harness.subprocess, "check_output", lambda *args, **kw: "postgres (PostgreSQL) 17.0"
    )
    roots = []

    def process(args, **kw):
        if args[0].endswith("initdb"):
            data = Path(args[args.index("-D") + 1])
            data.mkdir()
            roots.append(data.parent)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(harness.subprocess, "run", process)

    class FakeQueue:
        def __init__(self, dsn):
            pass

        def migrate(self):
            pass

        def enqueue(self, key):
            return {"id": "synthetic-task"}

        def events(self, task_id):
            return []

        def get(self, task_id):
            return {"state": "queued"}

    monkeypatch.setattr(queue, "QueueRepository", FakeQueue)

    def fail(*args):
        raise RuntimeError("synthetic stage failure")

    monkeypatch.setattr(
        smoke, "prepare", fail if stage == "prepare" else lambda *args: {"task": {}}
    )
    monkeypatch.setattr(smoke, "after_restart", fail)
    with pytest.raises(RuntimeError, match="synthetic stage failure"):
        harness.main()
    assert roots and all(not path.exists() for path in roots), (
        "harness must clean its owned scratch"
    )
    assert report.exists(), (
        f"{stage}: failure escaped, scratch/logs removed, requested report missing"
    )

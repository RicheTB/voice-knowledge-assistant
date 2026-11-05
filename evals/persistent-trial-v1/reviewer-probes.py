"""DEV030 independent fixture wiring probes: no services, sockets or real threads."""

import importlib.util
from importlib.abc import Loader
import io
import json
import os
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def wiring(monkeypatch, tmp_path):
    fixture = load("reviewer_fixture", "chat_fixture.py")
    trial = load("reviewer_support", "trial_support.py")
    retained = load("reviewer_retained", "trial_workspace.py")
    events, options = [], {"failure": None}

    def forbidden(*args, **kwargs):
        pytest.fail("unexpected process, network, database, signal or seed operation")

    monkeypatch.setattr(fixture.subprocess, "Popen", forbidden)
    monkeypatch.setattr(retained.local.psycopg, "connect", forbidden)
    monkeypatch.setattr(retained.local.signal, "signal", forbidden)
    monkeypatch.setattr(retained.local.os, "kill", forbidden)
    monkeypatch.setattr(fixture.socket, "create_connection", forbidden)
    monkeypatch.setattr(fixture.socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(fixture.subprocess, "check_output", lambda *a, **k: "postgres 17.0")

    class Listener:
        def bind(self, address):
            assert address == ("127.0.0.1", 0)

        def listen(self, count):
            pass

        def getsockname(self):
            return ("127.0.0.1", 12345)

        def close(self):
            events.append("listener_closed")

    monkeypatch.setattr(fixture.socket, "socket", Listener)

    class Repository:
        def __init__(self, dsn):
            assert dsn == "host=/private/tmp/reviewer-nonexistent user=synthetic dbname=synthetic"

        def __getattr__(self, name):
            return forbidden

    for name in ("WorkspaceRepository", "BillingRepository", "ChatRepository", "SourceRepository"):
        monkeypatch.setattr(fixture, name, Repository)

    def create_app(settings):
        assert settings.text_api_key is None
        assert settings.database_url.get_secret_value() == "host=/private/tmp/reviewer-nonexistent user=synthetic dbname=synthetic"
        events.append("app_created")
        return SimpleNamespace(state=SimpleNamespace(
            search_service=SimpleNamespace(search=lambda *a, **k: {"evidence": []}),
            chat_service=SimpleNamespace(runtime=None),
        ))

    monkeypatch.setattr(fixture, "create_app", create_app)
    monkeypatch.setenv("VKA_TEXT_API_KEY", "synthetic-env-sentinel")
    monkeypatch.setenv("VKA_DATABASE_URL", "synthetic-wrong-dsn")

    def runtime(**kwargs):
        assert isinstance(kwargs["transport"], fixture.httpx.MockTransport)
        assert kwargs["api_key"] == "synthetic-not-a-key"
        events.append("mock_runtime")
        return object()

    monkeypatch.setattr(fixture, "AgentRuntime", runtime)

    class Server:
        def __init__(self, config):
            self.started = False
            self.should_exit = False

        def run(self):
            forbidden()

    monkeypatch.setattr(fixture.uvicorn, "Config", lambda *a, **k: None)
    monkeypatch.setattr(fixture.uvicorn, "Server", Server)

    class Thread:
        def __init__(self, target, kwargs=None, name=None, daemon=False):
            self.target, self.name = target, name
            self.alive = False

        def start(self):
            if self.name == "vka-trial-worker":
                self.target()  # One bounded synchronous iteration, no thread.
            else:
                self.target.__self__.started = options["failure"] != "startup"
                self.alive = options["failure"] not in {"startup", "api_crash"}

        def is_alive(self):
            return self.alive

        def join(self, timeout):
            self.alive = False

    monkeypatch.setattr(fixture.threading, "Thread", Thread)

    def poll(repository, worker, stop, logger):
        if options["failure"] == "worker":
            raise RuntimeError("synthetic worker failure")
        stop.set()

    monkeypatch.setattr(fixture.source_worker, "poll_sources", poll)
    monkeypatch.setattr(trial, "index_one", forbidden)
    monkeypatch.setattr(fixture.shutil, "rmtree", forbidden)
    session = SimpleNamespace(root=tmp_path, fresh=False, dsn="host=/private/tmp/reviewer-nonexistent user=synthetic dbname=synthetic",
                              web_dist=tmp_path, token="synthetic-session-token-1234567890")
    args = SimpleNamespace(supplements=True, trial=True, removals=False, web_dist=tmp_path)

    def run(stdin="stop\n", failure=None):
        options["failure"] = failure
        monkeypatch.setattr(fixture.sys, "stdin", io.StringIO(stdin))
        fixture.run(args, trial, session=session, retained=retained)

    return run, events, retained, tmp_path


def test_resume_never_seeds_migrates_refunds_or_deletes(wiring, capsys):
    run, events, _, root = wiring
    run()
    assert events == ["app_created", "mock_runtime", "listener_closed"]
    assert json.loads((root / "control.json").read_text())["synthetic_only"] is True
    output = capsys.readouterr().out
    assert "synthetic-session-token" not in output
    assert '"data_deleted_on_exit": false' in output


@pytest.mark.parametrize("failure", ["eof", "worker", "startup"])
def test_non_clean_fixture_exit_propagates(wiring, failure):
    run, _, retained, _ = wiring
    with pytest.raises((retained.local.LocalError, RuntimeError)):
        run(stdin="" if failure == "eof" else "stop\n", failure=failure)


def test_api_thread_failure_must_not_count_as_clean_stop(wiring):
    run, _, retained, _ = wiring
    with pytest.raises((retained.local.LocalError, RuntimeError)):
        run(failure="api_crash")


def test_persistent_main_strips_libpq_environment_before_workspace(monkeypatch, tmp_path):
    fixture = load("reviewer_entry_fixture", "chat_fixture.py")
    retained = load("reviewer_entry_retained", "trial_workspace.py")
    (tmp_path / "index.html").write_text("<html><head></head><body></body></html>")
    monkeypatch.setenv("PGHOSTADDR", "192.0.2.123")
    monkeypatch.setenv("PGPASSWORD", "synthetic-not-a-password")
    monkeypatch.setattr(fixture.os, "umask", lambda _: 0o077)
    monkeypatch.setattr(fixture.sys, "argv", [
        "chat_fixture.py", "--trial", "--web-dist", str(tmp_path),
        "--workspace", str(tmp_path / "owned"), "--create-workspace",
    ])

    @contextmanager
    def workspace(*args, **kwargs):
        # No database helper is entered: inspect the environment at its boundary.
        has_ambient_pg = any(name in os.environ for name in ("PGHOSTADDR", "PGPASSWORD"))
        assert not has_ambient_pg, "ambient libpq variables reached workspace boundary"
        yield object()

    class StubLoader(Loader):
        def create_module(self, spec):
            return None

        def exec_module(self, module):
            module.workspace = workspace
            module.local = retained.local

    original = fixture.importlib.util.spec_from_file_location

    def spec(name, path):
        if name == "vka_retained_trial":
            return importlib.util.spec_from_loader(name, StubLoader())
        return original(name, path)

    monkeypatch.setattr(fixture.importlib.util, "spec_from_file_location", spec)
    monkeypatch.setattr(fixture, "run", lambda *a, **k: None)
    fixture.main()

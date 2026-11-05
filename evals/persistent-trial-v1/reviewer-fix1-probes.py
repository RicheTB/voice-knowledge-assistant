"""Fix1-only synchronous server-wrapper and temporary-entry boundary probes."""

import importlib.util
import os
import threading
from pathlib import Path

import pytest
import uvicorn

SPEC = importlib.util.spec_from_file_location(
    "reviewer_original_probes", Path(__file__).with_name("reviewer-probes.py")
)
original = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(original)
wiring = original.wiring


@pytest.mark.parametrize(
    "outcome",
    [
        "normal_shutdown",
        "unexpected_return",
        "exception_before_stop",
        "exception_after_stop",
        "return_during_worker_join",
    ],
)
def test_retained_server_wrapper_propagates_outcome(wiring, monkeypatch, outcome):
    run, events, retained, _ = wiring
    calls, api_target = [], []
    base_server, base_thread = uvicorn.Server, threading.Thread

    class StubServer(base_server):
        def run(self, *args, **kwargs):
            calls.append((outcome, self.should_exit))
            if outcome in {"exception_before_stop", "exception_after_stop"}:
                raise RuntimeError("synthetic API exception")
            return

    class StubThread(base_thread):
        def start(self):
            super().start()
            if self.name != "vka-trial-worker":
                api_target.append(self.target)
                if outcome in {"unexpected_return", "exception_before_stop"}:
                    self.target()  # Actual RetainedServer.run around the fake base.
                    self.alive = False

        def join(self, timeout):
            if self.name == "vka-trial-worker":
                if outcome == "return_during_worker_join":
                    api_target[0]()
            elif outcome in {"normal_shutdown", "exception_after_stop"}:
                assert self.target.__self__.should_exit
                self.target()
            super().join(timeout)

    monkeypatch.setattr(uvicorn, "Server", StubServer)
    monkeypatch.setattr(threading, "Thread", StubThread)
    if outcome == "normal_shutdown":
        run()
    else:
        with pytest.raises(retained.local.LocalError, match="trial_api_failed_workspace_preserved"):
            run()
    assert calls == [(outcome, outcome in {"normal_shutdown", "exception_after_stop"})]
    assert events[-1] == "listener_closed"


@pytest.mark.parametrize("trial", [True, False])
def test_temporary_entry_clears_libpq_and_vka_before_run(monkeypatch, tmp_path, trial):
    fixture = original.load("reviewer_fix1_temporary", "chat_fixture.py")
    names = ("PGHOSTADDR", "PGPASSWORD", "PGSERVICE", "VKA_TEXT_API_KEY", "VKA_DATABASE_URL")
    # Keep test-process environment changes local, including the entry's deletions.
    monkeypatch.setattr(fixture.os, "environ", dict(os.environ))
    for name in names:
        monkeypatch.setenv(name, "synthetic-unused-sentinel")
    (tmp_path / "index.html").write_text("<html><head></head><body></body></html>")
    argv = ["chat_fixture.py", "--web-dist", str(tmp_path)]
    if trial:
        argv.append("--trial")
    monkeypatch.setattr(fixture.sys, "argv", argv)
    visited = []

    def capture(args, support):
        leaked = any(name in os.environ for name in names)
        assert not leaked, "ambient database/config variables reached temporary run"
        assert args.workspace is None
        assert (support is not None) == trial
        visited.append(True)

    monkeypatch.setattr(fixture, "run", capture)
    fixture.main()
    assert visited == [True]

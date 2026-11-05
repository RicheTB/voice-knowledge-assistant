"""Retained synthetic workspace boundaries with all service operations replaced."""

import copy
import importlib.util
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "retained_trial_tests", Path(__file__).parents[1] / "scripts/trial_workspace.py"
)
trial = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(trial)


@pytest.fixture(autouse=True)
def no_services(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected subprocess, database or signal")

    monkeypatch.setattr(trial.local.subprocess, "Popen", forbidden)
    monkeypatch.setattr(trial.local.psycopg, "connect", forbidden)
    monkeypatch.setattr(trial.local.signal, "signal", forbidden)
    monkeypatch.setattr(trial.local.os, "kill", forbidden)


@pytest.fixture
def case(monkeypatch):
    # Short real canonical paths exercise the Unix socket length gate without PG.
    with tempfile.TemporaryDirectory(prefix="vka30-unit-", dir="/private/tmp") as temp:
        base = Path(temp)
        root, web = base / "owned", base / "source"
        web.mkdir()
        (web / "index.html").write_text("synthetic public build")
        expected = {"version": "synthetic", "pg_bin": str(base / "bin")}
        monkeypatch.setattr(trial, "binding", lambda _: copy.deepcopy(expected))
        monkeypatch.setattr(trial.local, "pg_configuration", lambda _: {"synthetic": "hash"})
        from vka_core.privacy import PrivacyRepository

        monkeypatch.setattr(PrivacyRepository, "migrate", lambda _: None)
        monkeypatch.setattr(trial.local, "verify_migrations", lambda _: None)

        @contextmanager
        def connect(_):
            yield object()

        monkeypatch.setattr(trial.local, "connect", connect)
        events = []

        def initialize(path):
            events.append("init")
            (path / "pgdata").mkdir(mode=0o700)
            (path / "socket").mkdir(mode=0o700)

        @contextmanager
        def database(config, *, verify):
            events.append(("start", verify))
            try:
                yield "123456"
            finally:
                events.append("stop")

        monkeypatch.setattr(trial, "create_database", initialize)
        monkeypatch.setattr(trial.local, "database", database)

        def prepare(source, destination, *, persistent):
            assert persistent
            destination.mkdir(mode=0o700)
            (destination / "index.html").write_text("synthetic retained banner")

        yield root, web, expected, events, prepare


def run_once(case, *, create=True):
    root, web, _, _, prepare = case
    with trial.workspace(root, web, create=create, prepare_web=prepare) as session:
        trial.replace_private(root, "control.json", {"synthetic": True})
        return session.token


def state(root):
    return json.loads((root / "trial.json").read_text())


def set_state(directory, **changes):
    trial.replace_private(directory, "trial.json", dict(state(directory), **changes))


def test_create_then_resume_preserves_data_rotates_token_and_never_reinitializes(case):
    root, _, _, events, _ = case
    first = run_once(case)
    (root / "synthetic-data.txt").write_text("keep source, conversation and ledger")
    assert state(root)["state"] == "stopped"
    second = run_once(case, create=False)
    assert first != second and (root / "api-token").read_text() == second + "\n"
    assert (root / "synthetic-data.txt").read_text() == "keep source, conversation and ledger"
    assert events == ["init", ("start", False), "stop", ("start", True), "stop"]
    assert (root.stat().st_mode & 0o777) == 0o700
    assert ((root / "trial.json").stat().st_mode & 0o777) == 0o600


def test_existing_directory_never_adopted_by_create(case):
    root, _, _, events, _ = case
    root.mkdir(mode=0o700)
    (root / "keep").write_text("existing")
    with pytest.raises(FileExistsError):
        run_once(case)
    assert (root / "keep").read_text() == "existing" and not events


def test_resume_missing_root_does_not_create(case):
    root, _, _, events, _ = case
    with pytest.raises(FileNotFoundError):
        run_once(case, create=False)
    assert not root.exists() and not events


@pytest.mark.parametrize("phase", ["initializing", "running", "failed", None, True])
def test_non_stopped_state_refuses_before_service(case, phase):
    root, _, _, events, _ = case
    run_once(case)
    set_state(root, state=phase)
    events.clear()
    with pytest.raises(trial.local.LocalError, match="not_cleanly_stopped"):
        run_once(case, create=False)
    assert not events


@pytest.mark.parametrize(
    "change",
    [
        {"format": True},
        {"mode": "production"},
        {"root": "/other"},
        {"uid": True},
        {"system_id": "0"},
        {"system_id": 123},
    ],
)
def test_wrong_identity_refuses_before_service(case, change):
    root, _, _, events, _ = case
    run_once(case)
    set_state(root, **change)
    events.clear()
    with pytest.raises(trial.local.LocalError, match="identity_invalid"):
        run_once(case, create=False)
    assert not events


def test_changed_runtime_or_copied_web_refuses_before_service(case):
    root, _, expected, events, _ = case
    run_once(case)
    events.clear()
    expected["version"] = "new"
    with pytest.raises(trial.local.LocalError, match="version_changed"):
        run_once(case, create=False)
    expected["version"] = "synthetic"
    (root / "web/index.html").write_text("changed")
    with pytest.raises(trial.local.LocalError, match="web_changed"):
        run_once(case, create=False)
    assert not events


def test_runtime_change_during_run_prevents_future_resume(case):
    root, web, expected, events, prepare = case
    with pytest.raises(trial.local.LocalError, match="changed_during_run"):
        with trial.workspace(root, web, create=True, prepare_web=prepare):
            expected["version"] = "drift"
    assert events[-1] == "stop" and state(root)["state"] == "running"


def test_exception_from_application_preserves_root_and_refuses_resume(case):
    root, web, _, events, prepare = case
    with pytest.raises(ValueError, match="synthetic failure"):
        with trial.workspace(root, web, create=True, prepare_web=prepare):
            raise ValueError("synthetic failure")
    assert root.exists() and state(root)["state"] == "running" and events[-1] == "stop"
    with pytest.raises(trial.local.LocalError, match="not_cleanly_stopped"):
        run_once(case, create=False)


def test_init_failure_keeps_initializing_and_no_retry(case, monkeypatch):
    root, _, _, events, _ = case

    def bad(_):
        raise ValueError("synthetic init failure")

    monkeypatch.setattr(trial, "create_database", bad)
    with pytest.raises(ValueError):
        run_once(case)
    assert state(root)["state"] == "initializing" and not events
    with pytest.raises(trial.local.LocalError, match="identity_invalid"):
        run_once(case, create=False)


def test_failed_stop_never_marks_stopped(case, monkeypatch):
    root, _, _, _, _ = case

    @contextmanager
    def bad(config, *, verify):
        yield "123456"
        raise ValueError("synthetic stop failure")

    monkeypatch.setattr(trial.local, "database", bad)
    with pytest.raises(ValueError, match="stop failure"):
        run_once(case)
    assert state(root)["state"] == "running"


def test_lock_rejects_second_use_before_service(case):
    root, _, _, events, _ = case
    run_once(case)
    events.clear()
    with trial.local.locked(root):
        with pytest.raises(trial.local.LocalError, match="busy"):
            run_once(case, create=False)
    assert not events and state(root)["state"] == "stopped"


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "permissions"])
def test_runtime_file_alias_or_unsafe_permissions_refuse(case, kind):
    root, _, _, events, _ = case
    run_once(case)
    events.clear()
    token = root / "api-token"
    original = token.read_bytes()
    if kind == "permissions":
        token.chmod(0o644)
    else:
        moved = root / "other-token"
        token.rename(moved)
        if kind == "symlink":
            token.symlink_to(moved)
        else:
            os.link(moved, token)
    with pytest.raises(trial.local.LocalError):
        run_once(case, create=False)
    assert not events and token.read_bytes() == original


def test_replace_private_refuses_arbitrary_names_and_links(case):
    root, _, _, _, _ = case
    run_once(case)
    with pytest.raises(trial.local.LocalError, match="file_denied"):
        trial.replace_private(root, "../escape", {})
    (root / "control.json").unlink()
    (root / "control.json").symlink_to(root / "api-token")
    with pytest.raises(trial.local.LocalError):
        trial.replace_private(root, "control.json", {})


def test_linked_web_never_reads_external_target(case):
    root, _, _, events, _ = case
    run_once(case)
    events.clear()
    (root / "web/alias").symlink_to(root / "api-token")
    with pytest.raises(trial.local.LocalError, match="symlink"):
        run_once(case, create=False)
    assert not events

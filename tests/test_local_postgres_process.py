import gc
import signal
import subprocess
import threading
import traceback
import weakref
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from vka_core import local_postgres_process as pg_process
from vka_core.local_postgres_process import OwnedPostgres, PostgresProcessError

COMMAND = ("/synthetic/bin/postgres", "-D", "/synthetic pgdata", "-c", "listen_addresses=")
PID = 4321
EXIT_CODE = 17


@pytest.fixture
def launch_args(tmp_path):
    return {"env": {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, "cwd": tmp_path, "log_fd": 11}


@pytest.fixture
def process_io(monkeypatch, sigchld):
    calls = Mock()
    child = SimpleNamespace(pid=PID, returncode=None, wait=calls.wait)

    def reap(*, timeout):
        assert child.returncode is None, "attempted to reap the same child twice"
        child.returncode = EXIT_CODE
        return child.returncode

    child.wait.side_effect = reap
    posix = SimpleNamespace(
        kill=calls.kill,
        waitid=calls.waitid,
        P_PID=1,
        WEXITED=1,
        WNOHANG=2,
        WNOWAIT=4,
    )
    popen = Mock(return_value=child)
    monkeypatch.setattr(pg_process, "os", posix)
    monkeypatch.setattr(pg_process.subprocess, "Popen", popen)
    monkeypatch.setattr(pg_process, "_ACTIVE", type(pg_process._ACTIVE)())
    monkeypatch.setattr(pg_process, "_WAIT_SCOPE_COUNT", 0)
    return SimpleNamespace(child=child, popen=popen, calls=calls, posix=posix)


@pytest.fixture
def sigchld(monkeypatch):
    state = SimpleNamespace(action=signal.SIG_DFL, no_cld_wait=False)

    def getsignal(signum):
        assert signum == signal.SIGCHLD
        return state.action

    def set_signal(signum, action):
        assert signum == signal.SIGCHLD
        previous = state.action
        state.action = action
        state.no_cld_wait = False
        return previous

    state.set_signal = Mock(side_effect=set_signal)
    monkeypatch.setattr(
        pg_process,
        "signal",
        SimpleNamespace(
            SIGCHLD=signal.SIGCHLD,
            SIGINT=signal.SIGINT,
            SIG_DFL=signal.SIG_DFL,
            SIG_IGN=signal.SIG_IGN,
            getsignal=getsignal,
            signal=state.set_signal,
        ),
    )
    monkeypatch.setattr(pg_process, "_PREVIOUS_SIGCHLD", pg_process._UNSET_SIGCHLD)
    return state


@pytest.fixture
def owner(process_io, launch_args):
    return OwnedPostgres.start(COMMAND, **launch_args)


def test_start_launches_foreground_postgres_with_supplied_environment(
    process_io, launch_args, monkeypatch
):
    monkeypatch.setenv("PGHOST", "ambient-synthetic-host")
    owner = OwnedPostgres.start(COMMAND, **launch_args)

    process_io.popen.assert_called_once_with(
        COMMAND,
        cwd=launch_args["cwd"],
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
        stdin=subprocess.DEVNULL,
        stdout=launch_args["log_fd"],
        stderr=subprocess.STDOUT,
        close_fds=True,
        start_new_session=True,
    )
    assert owner.pid == PID
    with pytest.raises(AttributeError):
        owner.pid = PID + 1
    assert not owner.reaped
    assert owner.returncode is None
    assert process_io.calls.mock_calls == []
    assert pg_process._ACTIVE[PID] is owner

    owner_ref = weakref.ref(owner)
    del owner
    gc.collect()
    owner = owner_ref()
    assert owner is not None
    assert pg_process._ACTIVE[PID] is owner
    assert owner.stop() == EXIT_CODE
    assert PID not in pg_process._ACTIVE


def test_spawn_failure_reports_static_error_without_private_diagnostics(process_io, launch_args):
    detail = "synthetic private path from Popen"
    process_io.popen.side_effect = OSError(detail)

    with pytest.raises(PostgresProcessError) as failure:
        OwnedPostgres.start(COMMAND, **launch_args)

    assert str(failure.value) == "migration_postgres_start_failed"
    assert detail not in "".join(traceback.format_exception(failure.value))
    assert process_io.calls.mock_calls == []


def test_spawn_failure_inside_wait_scope_preserves_sigchld_until_release(
    process_io, launch_args, sigchld
):
    sigchld.action = signal.SIG_IGN
    sigchld.no_cld_wait = True
    process_io.popen.side_effect = OSError("synthetic private spawn failure")
    OwnedPostgres.retain_child_wait_semantics()

    try:
        with pytest.raises(PostgresProcessError, match="^migration_postgres_start_failed$"):
            OwnedPostgres.start(COMMAND, **launch_args)

        assert sigchld.action == signal.SIG_DFL
        assert pg_process._PREVIOUS_SIGCHLD == signal.SIG_IGN
        assert pg_process._WAIT_SCOPE_COUNT == 1
        assert OwnedPostgres.restore_child_wait_semantics() is False

        OwnedPostgres.release_child_wait_semantics()
        assert sigchld.action == signal.SIG_IGN
        assert pg_process._PREVIOUS_SIGCHLD is pg_process._UNSET_SIGCHLD
        assert pg_process._WAIT_SCOPE_COUNT == 0
    finally:
        if pg_process._WAIT_SCOPE_COUNT:
            OwnedPostgres.release_child_wait_semantics()


@pytest.mark.parametrize(
    "original_action", [signal.SIG_IGN, signal.SIG_DFL], ids=["ignored", "default-with-nocldwait"]
)
def test_start_installs_waitable_sigchld_before_spawn_and_restores_action_after_reap(
    process_io, launch_args, sigchld, original_action
):
    sigchld.action = original_action
    # getsignal() reports the action without exposing SA_NOCLDWAIT.
    sigchld.no_cld_wait = original_action == signal.SIG_DFL

    def spawn(*args, **kwargs):
        assert sigchld.action == signal.SIG_DFL
        assert not sigchld.no_cld_wait
        return process_io.child

    process_io.popen.side_effect = spawn
    owner = OwnedPostgres.start(COMMAND, **launch_args)

    sigchld.set_signal.assert_called_once_with(signal.SIGCHLD, signal.SIG_DFL)
    OwnedPostgres.restore_child_wait_semantics()
    sigchld.set_signal.assert_called_once_with(signal.SIGCHLD, signal.SIG_DFL)
    assert owner.stop() == EXIT_CODE
    assert owner.reaped
    assert sigchld.action == signal.SIG_DFL
    OwnedPostgres.restore_child_wait_semantics()

    assert sigchld.action == original_action
    assert sigchld.set_signal.call_args_list == [
        call(signal.SIGCHLD, signal.SIG_DFL),
        call(signal.SIGCHLD, original_action),
    ]


def test_start_does_not_spawn_if_default_sigchld_action_cannot_be_set(
    process_io, launch_args, sigchld
):
    sigchld.action = signal.SIG_IGN
    sigchld.set_signal.side_effect = OSError("synthetic failure setting SIGCHLD")

    with pytest.raises(
        PostgresProcessError, match="^migration_postgres_reaping_semantics_unavailable$"
    ):
        OwnedPostgres.start(COMMAND, **launch_args)

    sigchld.set_signal.assert_any_call(signal.SIGCHLD, signal.SIG_DFL)
    process_io.popen.assert_not_called()
    assert sigchld.action == signal.SIG_IGN
    assert not pg_process._ACTIVE


def test_retained_wait_semantics_survive_reap_until_scope_release(process_io, launch_args, sigchld):
    sigchld.action = signal.SIG_IGN
    OwnedPostgres.retain_child_wait_semantics()
    owner = OwnedPostgres.start(COMMAND, **launch_args)

    assert owner.stop() == EXIT_CODE
    assert OwnedPostgres.restore_child_wait_semantics() is False
    assert sigchld.action == signal.SIG_DFL

    OwnedPostgres.release_child_wait_semantics()
    assert sigchld.action == signal.SIG_IGN


def test_stop_rejects_external_sigchld_ignore_before_signaling(process_io, launch_args, sigchld):
    owner = OwnedPostgres.start(COMMAND, **launch_args)
    sigchld.action = signal.SIG_IGN

    with pytest.raises(
        PostgresProcessError, match="^migration_postgres_reaping_semantics_changed$"
    ):
        owner.stop()

    assert process_io.calls.mock_calls == []
    assert not owner.reaped
    assert owner.returncode is None
    assert pg_process._ACTIVE[PID] is owner


@pytest.mark.parametrize("signal_error", [None, ProcessLookupError], ids=["sent", "esrch"])
def test_exited_unreaped_child_is_signaled_before_wait(owner, process_io, signal_error):
    calls = process_io.calls
    posix = process_io.posix
    calls.waitid.return_value = SimpleNamespace(si_pid=PID)

    def interrupt_unreaped_child(pid, signum):
        assert process_io.child.returncode is None
        if signal_error is not None:
            raise signal_error

    calls.kill.side_effect = interrupt_unreaped_child

    assert owner.exited_unreaped()
    assert not owner.reaped
    assert owner.returncode is None
    assert owner.stop() == EXIT_CODE
    assert calls.mock_calls == [
        call.waitid(posix.P_PID, PID, posix.WEXITED | posix.WNOHANG | posix.WNOWAIT),
        call.kill(PID, signal.SIGINT),
        call.wait(timeout=90),
    ]
    assert owner.reaped
    assert owner.returncode == EXIT_CODE


def test_stop_after_reap_returns_stored_result_without_signaling_or_waiting(owner, process_io):
    assert owner.stop(timeout=2) == EXIT_CODE
    assert owner.stop(timeout=3) == EXIT_CODE
    assert owner.reaped
    assert owner.returncode == EXIT_CODE
    assert process_io.calls.mock_calls == [call.kill(PID, signal.SIGINT), call.wait(timeout=2)]


def test_stop_timeout_preserves_unreaped_child_and_retry_does_not_resignal(owner, process_io):
    wait = process_io.child.wait
    reap = wait.side_effect
    wait.side_effect = subprocess.TimeoutExpired(COMMAND, 2)

    with pytest.raises(PostgresProcessError, match="^migration_postgres_stop_timeout$"):
        owner.stop(timeout=2)

    assert not owner.reaped
    assert owner.returncode is None
    assert process_io.child.returncode is None
    assert process_io.calls.mock_calls == [call.kill(PID, signal.SIGINT), call.wait(timeout=2)]

    wait.side_effect = reap
    assert owner.stop(timeout=3) == EXIT_CODE
    assert owner.stop() == EXIT_CODE
    assert owner.reaped
    assert owner.returncode == EXIT_CODE
    assert process_io.calls.mock_calls == [
        call.kill(PID, signal.SIGINT),
        call.wait(timeout=2),
        call.wait(timeout=3),
    ]


def test_interrupted_wait_records_reap_before_retry_with_reusable_pid(owner, process_io):
    wait = process_io.child.wait
    reap = wait.side_effect

    def reap_then_interrupt(*, timeout):
        reap(timeout=timeout)
        raise KeyboardInterrupt("synthetic interrupt after reap")

    wait.side_effect = reap_then_interrupt
    with pytest.raises(KeyboardInterrupt, match="synthetic interrupt after reap"):
        owner.stop(timeout=2)

    assert owner.reaped
    assert owner.returncode == EXIT_CODE
    assert owner.stop(timeout=3) == EXIT_CODE
    assert process_io.calls.mock_calls == [call.kill(PID, signal.SIGINT), call.wait(timeout=2)]


def test_concurrent_stop_waits_for_first_call_to_reap(owner, process_io, monkeypatch):
    first_in_wait = threading.Event()
    allow_reap = threading.Event()
    second_contended = threading.Event()
    lock = owner._lock

    class ObservedLock:
        def __enter__(self):
            if not lock.acquire(blocking=False):
                second_contended.set()
                assert lock.acquire(timeout=5)

        def __exit__(self, *_exc):
            lock.release()

    wait = process_io.child.wait
    reap = wait.side_effect

    def pause_reap(*, timeout):
        first_in_wait.set()
        assert allow_reap.wait(timeout=5)
        return reap(timeout=timeout)

    monkeypatch.setattr(owner, "_lock", ObservedLock())
    wait.side_effect = pause_reap
    expected = [call.kill(PID, signal.SIGINT), call.wait(timeout=2)]

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(owner.stop, timeout=2)
        try:
            assert first_in_wait.wait(timeout=5)
            second = pool.submit(owner.stop, timeout=3)
            assert second_contended.wait(timeout=5)
            assert not second.done()
            assert process_io.calls.mock_calls == expected
        finally:
            allow_reap.set()
        assert first.result(timeout=5) == EXIT_CODE
        assert second.result(timeout=5) == EXIT_CODE

    assert owner.reaped
    assert owner.returncode == EXIT_CODE
    assert process_io.calls.mock_calls == expected

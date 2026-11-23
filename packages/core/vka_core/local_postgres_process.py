"""Direct-child lifecycle for PostgreSQL started by migration operations.

The child remains unreaped until this owner sends the requested shutdown
signal. Keeping the ``Popen`` object registered prevents its destructor from
polling/reaping an exited child and releasing the PID before the stop path.
"""

import os
import signal
import subprocess
import sys
import threading


class PostgresProcessError(RuntimeError):
    """Static process-supervision failure safe for the local CLI boundary."""


_ACTIVE_LOCK = threading.Lock()
_ACTIVE = {}
_UNSET_SIGCHLD = object()
_PREVIOUS_SIGCHLD = _UNSET_SIGCHLD
_WAIT_SCOPE_COUNT = 0


def _activate_child_wait_semantics():
    """Make children waitable until every owned PostgreSQL process is reaped."""
    global _PREVIOUS_SIGCHLD

    current = signal.getsignal(signal.SIGCHLD)
    if _ACTIVE:
        if current != signal.SIG_DFL:
            raise PostgresProcessError("migration_postgres_reaping_semantics_changed")
        return
    if _PREVIOUS_SIGCHLD is not _UNSET_SIGCHLD:
        if current != signal.SIG_DFL:
            raise PostgresProcessError("migration_postgres_reaping_semantics_changed")
        return

    _PREVIOUS_SIGCHLD = current
    try:
        signal.signal(signal.SIGCHLD, signal.SIG_DFL)
        if signal.getsignal(signal.SIGCHLD) != signal.SIG_DFL:
            raise ValueError
    except (OSError, ValueError):
        try:
            signal.signal(signal.SIGCHLD, current)
        except (OSError, ValueError):
            pass
        _PREVIOUS_SIGCHLD = _UNSET_SIGCHLD
        raise PostgresProcessError("migration_postgres_reaping_semantics_unavailable") from None


def _restore_child_wait_semantics():
    """Restore the caller's SIGCHLD disposition after all owned children reap."""
    global _PREVIOUS_SIGCHLD

    if _ACTIVE or _WAIT_SCOPE_COUNT or _PREVIOUS_SIGCHLD is _UNSET_SIGCHLD:
        return
    if signal.getsignal(signal.SIGCHLD) != signal.SIG_DFL:
        raise PostgresProcessError("migration_postgres_reaping_semantics_changed")
    previous = _PREVIOUS_SIGCHLD
    try:
        signal.signal(signal.SIGCHLD, previous)
    except (OSError, ValueError):
        raise PostgresProcessError("migration_postgres_reaping_semantics_unavailable") from None
    _PREVIOUS_SIGCHLD = _UNSET_SIGCHLD


class OwnedPostgres:
    """A foreground PostgreSQL child whose PID cannot be reused before stop."""

    def __init__(self, process):
        self._process = process
        self._lock = threading.Lock()
        self._signal_sent = False
        self._reaped = False
        self._returncode = None

    @classmethod
    def start(cls, command, *, env, cwd, log_fd):
        """Spawn PostgreSQL directly and retain its child handle globally."""
        with _ACTIVE_LOCK:
            _activate_child_wait_semantics()
            try:
                process = subprocess.Popen(
                    command,
                    cwd=cwd,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=log_fd,
                    stderr=subprocess.STDOUT,
                    close_fds=True,
                    start_new_session=True,
                )
            except Exception:
                _restore_child_wait_semantics()
                raise PostgresProcessError("migration_postgres_start_failed") from None

            owner = cls(process)
            # The strong reference is deliberate: Popen.__del__ polls the child.
            # Until stop() reaps it, that poll could release a PID that cleanup
            # still intends to signal.
            _ACTIVE[process.pid] = owner
        return owner

    @classmethod
    def restore_child_wait_semantics(cls):
        """Restore the previous SIGCHLD action once no owned child remains."""
        with _ACTIVE_LOCK:
            if _ACTIVE or _WAIT_SCOPE_COUNT:
                return False
            _restore_child_wait_semantics()
            return True

    @classmethod
    def retain_child_wait_semantics(cls):
        """Keep children waitable across post-cleanup subprocess checks."""
        global _WAIT_SCOPE_COUNT
        with _ACTIVE_LOCK:
            _activate_child_wait_semantics()
            _WAIT_SCOPE_COUNT += 1

    @classmethod
    def release_child_wait_semantics(cls):
        """Release one wait-semantics scope and restore the caller's handler."""
        global _WAIT_SCOPE_COUNT
        with _ACTIVE_LOCK:
            if _WAIT_SCOPE_COUNT <= 0:
                raise PostgresProcessError("migration_postgres_reaping_scope_invalid")
            _WAIT_SCOPE_COUNT -= 1
            if _WAIT_SCOPE_COUNT == 0:
                _restore_child_wait_semantics()

    @property
    def pid(self):
        return self._process.pid

    @property
    def reaped(self):
        with self._lock:
            return self._reaped

    @property
    def returncode(self):
        with self._lock:
            return self._returncode

    def exited_unreaped(self):
        """Report child exit without consuming its wait status, when supported."""
        with self._lock:
            if self._reaped:
                return True
            if signal.getsignal(signal.SIGCHLD) != signal.SIG_DFL:
                raise PostgresProcessError("migration_postgres_reaping_semantics_changed")
            waitid = getattr(os, "waitid", None)
            options = getattr(os, "WEXITED", 0) | getattr(os, "WNOHANG", 0)
            nowait = getattr(os, "WNOWAIT", None)
            if waitid is None or not options or nowait is None:
                if sys.platform != "darwin":
                    return False
                try:
                    result = subprocess.run(
                        ["/bin/ps", "-p", str(self._process.pid), "-o", "stat="],
                        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", "TZ": "UTC"},
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        timeout=3,
                        check=False,
                    )
                except (OSError, subprocess.TimeoutExpired):
                    raise PostgresProcessError(
                        "migration_postgres_process_state_unverified"
                    ) from None
                if result.returncode != 0 or result.stderr:
                    raise PostgresProcessError("migration_postgres_process_state_unverified")
                state = result.stdout.decode("ascii", errors="replace").strip()
                if not state:
                    raise PostgresProcessError("migration_postgres_process_state_unverified")
                return state.startswith("Z")
            try:
                result = waitid(os.P_PID, self._process.pid, options | nowait)
            except (ChildProcessError, OSError):
                raise PostgresProcessError("migration_postgres_process_state_unverified") from None
            return result is not None and result.si_pid != 0

    def _remember_reaped(self, returncode):
        self._reaped = True
        self._returncode = returncode
        with _ACTIVE_LOCK:
            if _ACTIVE.get(self._process.pid) is self:
                del _ACTIVE[self._process.pid]

    def stop(self, *, timeout=90):
        """Send SIGINT once, then reap; concurrent/repeated calls are safe."""
        if type(timeout) not in (int, float) or timeout <= 0:
            raise PostgresProcessError("migration_postgres_stop_timeout_invalid")

        with self._lock:
            if self._reaped:
                return self._returncode

            if signal.getsignal(signal.SIGCHLD) != signal.SIG_DFL:
                raise PostgresProcessError("migration_postgres_reaping_semantics_changed")

            # Reading returncode does not call poll()/waitpid(). A non-None
            # value means this handle has already reaped the child.
            if self._process.returncode is not None:
                self._remember_reaped(self._process.returncode)
                return self._returncode

            if not self._signal_sent:
                try:
                    os.kill(self._process.pid, signal.SIGINT)
                    self._signal_sent = True
                except ProcessLookupError:
                    # The child exited on its own. It is still unreaped, so
                    # this PID cannot have been reassigned to another process.
                    self._signal_sent = True
                except OSError:
                    raise PostgresProcessError("migration_postgres_signal_failed") from None

            try:
                returncode = self._process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                raise PostgresProcessError("migration_postgres_stop_timeout") from None
            except BaseException:
                # wait() may reap successfully and then be interrupted before
                # returning. Remember that fact so a later cleanup cannot
                # signal this now-reusable numeric PID.
                if self._process.returncode is not None:
                    self._remember_reaped(self._process.returncode)
                raise

            self._remember_reaped(returncode)
            return returncode

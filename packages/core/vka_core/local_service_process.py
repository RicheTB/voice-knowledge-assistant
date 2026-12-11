"""Start owned local services behind a durable-registration gate."""

import json
import os
import select
import signal
import subprocess
import sys
import time

from vka_core import local_process_probe


class ServiceProcessError(RuntimeError):
    """An owned service process could not be safely started or stopped."""


_SUPERVISOR = r"""
import os, signal, subprocess, sys

gate_fd, status_fd = int(sys.argv[1]), int(sys.argv[2])
command = __import__('json').loads(sys.argv[5])
try:
    release = os.read(gate_fd, 1)
finally:
    os.close(gate_fd)
if release != b'1':
    os.write(status_fd, b'ABORT\n')
    os.close(status_fd)
    raise SystemExit(125)

child = None
def stop_child(_signum, _frame):
    if child is not None and child.poll() is None:
        try:
            child.terminate()
        except ProcessLookupError:
            pass

signal.signal(signal.SIGTERM, stop_child)
signal.signal(signal.SIGINT, stop_child)
try:
    child = subprocess.Popen(command, stdin=subprocess.DEVNULL, close_fds=True)
except OSError:
    os.write(status_fd, b'ERROR\n')
    os.close(status_fd)
    raise SystemExit(126)
os.write(status_fd, ('READY %d\n' % child.pid).encode('ascii'))
os.close(status_fd)
raise SystemExit(child.wait())
"""


# Keep API and model credentials out of both worker supervisors and their children.
_WORKER_ENV = frozenset({
    "PATH", "LC_ALL", "LANG", "TZ", "VKA_DATABASE_URL", "VKA_LOG_LEVEL",
    "VKA_WORKER_POLL_INTERVAL_SECONDS", "VKA_APP_ENV",
})


def _service_env(role, env):
    if role in ("sources", "imports"):
        return {key: value for key, value in env.items() if key in _WORKER_ENV}
    return env


class GatedService:
    """A stable process-group leader that starts one service after release."""

    def __init__(self, process, gate_fd, status_fd, identity):
        self.process = process
        self._gate_fd = gate_fd
        self._status_fd = status_fd
        self.identity = identity
        self._released = False

    @classmethod
    def start(cls, command, *, env, cwd, log_fd, run_id, role):
        if (
            type(command) is not list
            or not command
            or any(type(arg) is not str for arg in command)
            or type(run_id) is not str
            or type(role) is not str
        ):
            raise ServiceProcessError("service_command_invalid")
        gate_read = gate_write = status_read = status_write = -1
        marker = f"--vka-local-run-id={run_id}"
        role_marker = f"--vka-local-role={role}"
        process = None
        try:
            try:
                gate_read, gate_write = os.pipe()
                status_read, status_write = os.pipe()
            except OSError:
                raise ServiceProcessError("service_pipe_create_failed") from None
            argv = [
                sys.executable,
                "-I",
                "-B",
                "-c",
                _SUPERVISOR,
                str(gate_read),
                str(status_write),
                marker,
                role_marker,
                json.dumps(command, ensure_ascii=True, separators=(",", ":")),
            ]
            process = subprocess.Popen(
                argv,
                cwd=cwd,
                env=_service_env(role, env),
                stdin=subprocess.DEVNULL,
                stdout=log_fd,
                stderr=log_fd,
                close_fds=True,
                pass_fds=(gate_read, status_write),
                start_new_session=True,
            )
            os.close(gate_read)
            gate_read = -1
            os.close(status_write)
            status_write = -1
            identity = local_process_probe.identity(process.pid)
            if identity["pgid"] != process.pid:
                raise ServiceProcessError("service_process_group_invalid")
            return cls(process, gate_write, status_read, identity)
        except BaseException:
            for fd in (gate_read, gate_write, status_read, status_write):
                if fd >= 0:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
            if process is not None:
                try:
                    if process.poll() is None or local_process_probe.process_group_exists(
                        process.pid
                    ):
                        os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                except OSError:
                    raise ServiceProcessError("service_start_cleanup_failed") from None
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    raise ServiceProcessError("service_start_cleanup_incomplete") from None
                try:
                    members = local_process_probe.process_group_members(process.pid)
                    exists = local_process_probe.process_group_exists(process.pid)
                except local_process_probe.ProcessProbeError:
                    raise ServiceProcessError("service_start_cleanup_probe_failed") from None
                if members or exists:
                    raise ServiceProcessError("service_start_cleanup_incomplete")
            raise

    def release(self, *, timeout=10):
        if self._released or self._gate_fd is None:
            raise ServiceProcessError("service_gate_already_closed")
        try:
            if os.write(self._gate_fd, b"1") != 1:
                raise ServiceProcessError("service_gate_release_failed")
        except OSError:
            raise ServiceProcessError("service_gate_release_failed") from None
        finally:
            os.close(self._gate_fd)
            self._gate_fd = None
        self._released = True
        ready = self._read_status(timeout)
        if not ready.startswith(b"READY "):
            try:
                self.process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                raise ServiceProcessError("service_child_start_timeout") from None
            self._assert_group_gone()
            raise ServiceProcessError("service_child_start_failed")
        try:
            child_pid = int(ready[6:].strip())
        except ValueError:
            try:
                self.process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                raise ServiceProcessError("service_child_start_timeout") from None
            self._assert_group_gone()
            raise ServiceProcessError("service_child_start_failed") from None
        if child_pid < 1 or child_pid == self.identity["pid"]:
            raise ServiceProcessError("service_child_start_failed")
        return child_pid

    def abort(self, *, timeout=10):
        """Close a held gate, then prove the supervisor and group are gone."""
        if self._gate_fd is not None:
            os.close(self._gate_fd)
            self._gate_fd = None
        try:
            self.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            raise ServiceProcessError("service_start_abort_timeout") from None
        self._assert_group_gone()
        return self.process.returncode

    def stop(self, *, timeout=150):
        """Signal only the still-matching process group recorded at registration."""
        if not self._released:
            return self.abort(timeout=min(timeout, 10))
        returncode = self.process.poll()
        if returncode is not None:
            self.process.wait(timeout=0)
            self._assert_group_gone()
            return returncode
        try:
            status = local_process_probe.identity_status(self.identity)
        except local_process_probe.ProcessProbeError:
            raise ServiceProcessError("service_process_identity_unavailable") from None
        if status == "mismatch":
            raise ServiceProcessError("service_process_identity_changed")
        if status == "absent":
            try:
                self.process.wait(timeout=0)
            except subprocess.TimeoutExpired:
                raise ServiceProcessError("service_process_identity_unavailable") from None
            self._assert_group_gone()
            return self.process.returncode
        try:
            os.killpg(self.identity["pgid"], signal.SIGTERM)
        except ProcessLookupError:
            pass
        except OSError:
            raise ServiceProcessError("service_process_group_signal_failed") from None
        deadline = time.monotonic() + timeout
        try:
            self.process.wait(timeout=max(0.1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            raise ServiceProcessError("shutdown_incomplete_preserve_dependencies") from None
        while True:
            try:
                self._assert_group_gone()
                break
            except ServiceProcessError:
                if time.monotonic() >= deadline:
                    raise ServiceProcessError(
                        "shutdown_incomplete_preserve_dependencies"
                    ) from None
                time.sleep(0.05)
        return self.process.returncode

    def close(self):
        for name in ("_gate_fd", "_status_fd"):
            fd = getattr(self, name)
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
                setattr(self, name, None)

    def _read_status(self, timeout):
        deadline = time.monotonic() + timeout
        data = bytearray()
        while b"\n" not in data:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ServiceProcessError("service_child_start_timeout")
            ready, _, _ = select.select([self._status_fd], [], [], remaining)
            if not ready:
                raise ServiceProcessError("service_child_start_timeout")
            chunk = os.read(self._status_fd, 256)
            if not chunk:
                raise ServiceProcessError("service_child_start_failed")
            data.extend(chunk)
            if len(data) > 256:
                raise ServiceProcessError("service_child_start_failed")
        line, _, remainder = data.partition(b"\n")
        if remainder:
            raise ServiceProcessError("service_child_start_failed")
        return line

    def _assert_group_gone(self):
        try:
            status = local_process_probe.identity_status(self.identity)
            members = local_process_probe.process_group_members(self.identity["pgid"])
            exists = local_process_probe.process_group_exists(self.identity["pgid"])
        except local_process_probe.ProcessProbeError:
            raise ServiceProcessError("service_exit_probe_failed") from None
        if status != "absent" or members or exists:
            raise ServiceProcessError("service_process_group_residue")


__all__ = ["GatedService", "ServiceProcessError"]

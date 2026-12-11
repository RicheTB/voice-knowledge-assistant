"""Fail-closed process identity probes for the explicit local service runner."""

import errno
import hashlib
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


class ProcessProbeError(RuntimeError):
    """The OS could not provide enough evidence to identify a process safely."""


def _digest_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _run_ps(*args):
    try:
        result = subprocess.run(
            ["/bin/ps", *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", "TZ": "UTC"},
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ProcessProbeError("process_probe_unavailable") from None
    return result


def _darwin_snapshot(pid):
    started = _run_ps("-p", str(pid), "-o", "lstart=")
    command = _run_ps("-ww", "-p", str(pid), "-o", "command=")
    if started.returncode != 0 or command.returncode != 0 or started.stderr or command.stderr:
        raise ProcessProbeError("process_probe_unavailable")
    try:
        start_text = started.stdout.decode("ascii").strip()
        start = datetime.strptime(start_text, "%a %b %d %H:%M:%S %Y").replace(
            tzinfo=timezone.utc
        )
        command_line = command.stdout.rstrip(b"\r\n")
        if not command_line:
            raise ValueError
        import ctypes

        libproc = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
        path_buffer = ctypes.create_string_buffer(4096)
        length = libproc.proc_pidpath(int(pid), path_buffer, len(path_buffer))
        if length <= 0:
            raise ProcessProbeError("process_probe_unavailable")
        executable = os.path.realpath(os.fsdecode(path_buffer.raw[:length]))
        return {
            "os_start_ns": int(start.timestamp() * 1_000_000_000),
            "exe_path": executable,
            "argv_sha256": hashlib.sha256(command_line).hexdigest(),
        }
    except (UnicodeError, ValueError, OSError):
        raise ProcessProbeError("process_probe_unavailable") from None


def _linux_snapshot(pid):
    base = Path("/proc") / str(pid)
    try:
        stat_line = (base / "stat").read_text()
    except FileNotFoundError:
        return None
    except OSError:
        raise ProcessProbeError("process_probe_unavailable") from None
    try:
        rest = stat_line[stat_line.rfind(")") + 2 :].split()
        start_ticks = int(rest[19])
        boot_time = next(
            int(line.split()[1])
            for line in Path("/proc/stat").read_text().splitlines()
            if line.startswith("btime ")
        )
        start_ns = int((boot_time + start_ticks / os.sysconf("SC_CLK_TCK")) * 1_000_000_000)
        executable = os.path.realpath(base / "exe")
        argv = (base / "cmdline").read_bytes()
        if not argv:
            raise ValueError
        return {
            "os_start_ns": start_ns,
            "exe_path": executable,
            "argv_sha256": hashlib.sha256(argv).hexdigest(),
        }
    except (OSError, StopIteration, ValueError, IndexError):
        raise ProcessProbeError("process_probe_unavailable") from None


def process_snapshot(pid):
    """Return OS-observed identity fields, or None when the PID does not exist."""
    if type(pid) is not int or pid < 1:
        raise ProcessProbeError("process_probe_invalid_pid")
    if sys.platform == "darwin":
        snapshot = _darwin_snapshot(pid)
    elif sys.platform.startswith("linux"):
        snapshot = _linux_snapshot(pid)
    else:
        raise ProcessProbeError("process_probe_platform_unsupported")
    if snapshot is None:
        return None
    try:
        snapshot["exe_sha256"] = _digest_file(snapshot["exe_path"])
        snapshot["pgid"] = os.getpgid(pid)
    except ProcessLookupError:
        return None
    except (OSError, PermissionError):
        raise ProcessProbeError("process_probe_unavailable") from None
    return snapshot


def identity(pid):
    """Capture the complete F1 identity record for a currently live PID."""
    snapshot = process_snapshot(pid)
    if snapshot is None:
        raise ProcessProbeError("process_disappeared_during_probe")
    return {
        "pid": pid,
        "pgid": snapshot["pgid"],
        "os_start_ns": snapshot["os_start_ns"],
        "exe_path": snapshot["exe_path"],
        "exe_sha256": snapshot["exe_sha256"],
        "argv_sha256": snapshot["argv_sha256"],
    }


def process_argv(pid):
    """Return kernel argv with argument boundaries, never ps display splitting."""
    if type(pid) is not int or pid < 1:
        raise ProcessProbeError("process_probe_invalid_pid")
    try:
        if sys.platform == "darwin":
            argv = _darwin_process_argv(pid)
        elif sys.platform.startswith("linux"):
            argv = (Path("/proc") / str(pid) / "cmdline").read_bytes().split(b"\0")
            if argv and argv[-1] == b"":
                argv.pop()
        else:
            raise ProcessProbeError("process_probe_platform_unsupported")
        if not argv:
            raise ProcessProbeError("process_probe_unavailable")
        return [os.fsdecode(value) for value in argv]
    except OSError:
        raise ProcessProbeError("process_probe_unavailable") from None


def identity_status(record):
    """Return absent, match, or mismatch; uncertainty raises instead of guessing."""
    try:
        os.kill(record["pid"], 0)
    except ProcessLookupError:
        return "absent"
    except PermissionError:
        raise ProcessProbeError("process_probe_permission_denied") from None
    except OSError as exc:
        if exc.errno == errno.ESRCH:
            return "absent"
        raise ProcessProbeError("process_probe_unavailable") from None
    try:
        snapshot = process_snapshot(record["pid"])
    except ProcessProbeError:
        if _pid_is_gone(record["pid"]):
            return "absent"
        raise
    if snapshot is None:
        if _pid_is_gone(record["pid"]):
            return "absent"
        raise ProcessProbeError("process_probe_unavailable")
    expected = (
        record["pgid"],
        record["os_start_ns"],
        record["exe_path"],
        record["exe_sha256"],
        record["argv_sha256"],
    )
    actual = tuple(
        snapshot[key]
        for key in ("pgid", "os_start_ns", "exe_path", "exe_sha256", "argv_sha256")
    )
    if record["pgid"] is None:
        expected = expected[1:]
        actual = actual[1:]
    return "match" if actual == expected else "mismatch"


def _pid_is_gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        raise ProcessProbeError("process_probe_permission_denied") from None
    except OSError as exc:
        if exc.errno == errno.ESRCH:
            return True
        raise ProcessProbeError("process_probe_unavailable") from None
    return False


def process_group_exists(pgid):
    """Only ESRCH from killpg proves the group is gone."""
    if type(pgid) is not int or pgid < 1:
        raise ProcessProbeError("process_probe_invalid_pgid")
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        raise ProcessProbeError("process_group_probe_permission_denied") from None
    except OSError as exc:
        if exc.errno == errno.ESRCH:
            return False
        raise ProcessProbeError("process_group_probe_unavailable") from None
    return True


def process_group_members(pgid):
    """List live PIDs currently assigned to a process group."""
    if type(pgid) is not int or pgid < 1:
        raise ProcessProbeError("process_probe_invalid_pgid")
    if sys.platform.startswith("linux"):
        result = []
        for entry in Path("/proc").iterdir():
            if not re.fullmatch(r"[0-9]+", entry.name):
                continue
            try:
                line = (entry / "stat").read_text()
                fields = line[line.rfind(")") + 2 :].split()
                if int(fields[2]) == pgid:
                    result.append(int(entry.name))
            except FileNotFoundError:
                continue
            except (OSError, ValueError, IndexError):
                raise ProcessProbeError("process_group_probe_incomplete") from None
        return sorted(result)
    if sys.platform == "darwin":
        result = _run_ps("-Ao", "pid=,pgid=")
        if result.returncode != 0 or result.stderr:
            raise ProcessProbeError("process_group_probe_incomplete")
        members = []
        try:
            for line in result.stdout.decode("ascii").splitlines():
                pid_text, group_text = line.split()
                if int(group_text) == pgid:
                    members.append(int(pid_text))
        except (UnicodeError, ValueError):
            raise ProcessProbeError("process_group_probe_incomplete") from None
        return sorted(members)
    raise ProcessProbeError("process_probe_platform_unsupported")


def processes_in_directory(directory):
    """List same-user PIDs whose current working directory is under a run dir."""
    directory = os.path.realpath(directory)
    if sys.platform.startswith("linux"):
        result = []
        for entry in Path("/proc").iterdir():
            if not re.fullmatch(r"[0-9]+", entry.name):
                continue
            try:
                if entry.stat().st_uid != os.geteuid():
                    continue
                cwd = os.readlink(entry / "cwd")
            except FileNotFoundError:
                continue
            except PermissionError:
                raise ProcessProbeError("process_census_permission_denied") from None
            except OSError:
                raise ProcessProbeError("process_census_incomplete") from None
            if _is_beneath(cwd, directory):
                result.append(int(entry.name))
        return sorted(set(result))
    if sys.platform == "darwin":
        try:
            result = subprocess.run(
                [
                    "/usr/sbin/lsof",
                    "-Fpn",
                    "-a",
                    "-d",
                    "cwd",
                    "-u",
                    str(os.geteuid()),
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", "TZ": "UTC"},
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            raise ProcessProbeError("process_census_unavailable") from None
        if result.returncode != 0 or result.stderr:
            raise ProcessProbeError("process_census_incomplete")
        current_pid = None
        candidates = []
        try:
            for field in result.stdout.decode("utf-8").splitlines():
                if field.startswith("p"):
                    current_pid = int(field[1:])
                elif field.startswith("n") and current_pid is not None:
                    if _is_beneath(field[1:], directory):
                        candidates.append(current_pid)
        except (UnicodeError, ValueError):
            raise ProcessProbeError("process_census_incomplete") from None
        return sorted(set(candidates))
    raise ProcessProbeError("process_probe_platform_unsupported")


def processes_for_run(directory, run_id):
    """Find same-user processes by cwd or persistent run marker in their argv."""
    if type(run_id) is not str or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", run_id):
        raise ProcessProbeError("process_census_invalid_run_id")
    directory = os.path.realpath(directory)
    marker = f"--vka-local-run-id={run_id}"
    candidates = set(processes_in_directory(directory))
    if sys.platform.startswith("linux"):
        for entry in Path("/proc").iterdir():
            if not re.fullmatch(r"[0-9]+", entry.name):
                continue
            try:
                if entry.stat().st_uid != os.geteuid():
                    continue
                argv = (entry / "cmdline").read_bytes()
            except FileNotFoundError:
                continue
            except PermissionError:
                raise ProcessProbeError("process_census_permission_denied") from None
            except OSError:
                raise ProcessProbeError("process_census_incomplete") from None
            if _argv_matches_run(argv.split(b"\0"), marker, directory):
                candidates.add(int(entry.name))
    elif sys.platform == "darwin":
        result = _run_ps("-Ao", "uid=,pid=", "-ww")
        if result.returncode != 0 or result.stderr:
            raise ProcessProbeError("process_census_incomplete")
        try:
            for line in result.stdout.decode("utf-8").splitlines():
                uid_text, pid_text = line.split()
                if int(uid_text) != os.geteuid():
                    continue
                try:
                    argv = _darwin_process_argv(int(pid_text))
                except ProcessProbeError:
                    # A zombie has no address space or live file descriptors.
                    # Confirm the exact PID after the failed read, never guess from errno.
                    status = _run_ps("-p", pid_text, "-o", "pid=,state=")
                    fields = status.stdout.split()
                    if (
                        status.returncode == 0
                        and not status.stderr
                        and len(fields) == 2
                        and fields[0] == pid_text.encode("ascii")
                        and fields[1].startswith(b"Z")
                    ):
                        continue
                    raise
                if argv is not None and _argv_matches_run(argv, marker, directory):
                    candidates.add(int(pid_text))
        except (UnicodeError, ValueError):
            raise ProcessProbeError("process_census_incomplete") from None
    else:
        raise ProcessProbeError("process_probe_platform_unsupported")
    candidates.discard(os.getpid())
    return sorted(candidates)


def _argv_matches_run(argv, marker, directory):
    for raw_arg in argv:
        if not raw_arg:
            continue
        arg = os.fsdecode(raw_arg)
        if marker == arg:
            return True
        path_args = [arg]
        if "=" in arg:
            path_args.append(arg.split("=", 1)[1])
        for path_arg in path_args:
            if path_arg == directory or path_arg.startswith(directory + os.sep):
                return True
    return False


def _darwin_process_argv(pid):
    """Read the kernel's original argv bytes without ps display/encoding loss."""
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    sysctl = libc.sysctl
    sysctl.argtypes = [
        ctypes.POINTER(ctypes.c_int),
        ctypes.c_uint,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_size_t),
        ctypes.c_void_p,
        ctypes.c_size_t,
    ]
    sysctl.restype = ctypes.c_int
    mib = (ctypes.c_int * 3)(1, 49, pid)  # CTL_KERN, KERN_PROCARGS2, pid
    size = ctypes.c_size_t()
    if sysctl(mib, 3, None, ctypes.byref(size), None, 0) != 0:
        if ctypes.get_errno() == errno.ESRCH:
            return None
        raise ProcessProbeError("process_census_incomplete") from None
    if size.value < 5 or size.value > 1024 * 1024:
        raise ProcessProbeError("process_census_incomplete")
    raw_buffer = ctypes.create_string_buffer(size.value)
    actual_size = ctypes.c_size_t(size.value)
    if sysctl(mib, 3, raw_buffer, ctypes.byref(actual_size), None, 0) != 0:
        if ctypes.get_errno() == errno.ESRCH:
            return None
        raise ProcessProbeError("process_census_incomplete") from None
    raw = raw_buffer.raw[: actual_size.value]
    argc = int.from_bytes(raw[:4], byteorder=sys.byteorder, signed=True)
    if argc < 1 or argc > 4096:
        raise ProcessProbeError("process_census_incomplete")
    executable_end = raw.find(b"\0", 4)
    if executable_end < 0:
        raise ProcessProbeError("process_census_incomplete")
    offset = executable_end + 1
    while offset < len(raw) and raw[offset] == 0:
        offset += 1
    argv = []
    for _ in range(argc):
        end = raw.find(b"\0", offset)
        if end < 0:
            raise ProcessProbeError("process_census_incomplete")
        argv.append(raw[offset:end])
        offset = end + 1
    return argv


def _is_beneath(path, directory):
    try:
        return os.path.commonpath((os.path.realpath(path), directory)) == directory
    except (OSError, ValueError):
        raise ProcessProbeError("process_census_incomplete") from None

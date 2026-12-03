"""Run real PG tests in a disposable, private Unix-socket-only PostgreSQL 17 cluster."""

import argparse
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


class HarnessTerminated(RuntimeError):
    """Controlled termination requested while pytest owns isolated processes."""


_MAIN_SIGNAL_REQUESTS = []


def _record_main_signal(signum, _frame):
    if not _MAIN_SIGNAL_REQUESTS:
        _MAIN_SIGNAL_REQUESTS.append(signum)


def _check_main_signal():
    if _MAIN_SIGNAL_REQUESTS:
        _raise_harness_signal(_MAIN_SIGNAL_REQUESTS[0])


def _pg_test_temp_parent():
    """Choose a short writable temp parent for private Unix-socket clusters."""
    try:
        path = Path("/tmp").resolve(strict=True)
    except OSError as exc:
        raise RuntimeError("/tmp is unavailable for the PG test cluster") from exc
    if path.is_dir() and os.access(path, os.W_OK | os.X_OK):
        return path
    raise RuntimeError("/tmp is not writable for the PG test cluster")


def _save_import_failure(path, stage):
    """Keep the first report before owned scratch cleanup; never include exception input."""
    if path is None or path.exists() or path.is_symlink():
        return
    from vka_core.vector_cli import write_new

    try:
        write_new(
            path,
            dict(
                schema_version=1,
                status="failed",
                stage=stage,
                error_code="verification_failed",
                model_approval=False,
            ),
        )
    except Exception:
        print("Failure report could not be saved; verification remains failed.", file=sys.stderr)


def _restore_child_signal_mask(mask):
    """Undo only the launcher's temporary mask, preserving the caller's mask."""
    signal.pthread_sigmask(signal.SIG_SETMASK, mask)


def _run_pytest(command, *, cwd, env, timeout):
    """Run pytest in an owned process group and bound timeout cleanup."""
    process = None
    requested_signals = []

    def request_shutdown(signum, _frame):
        if not requested_signals:
            requested_signals.append(signum)

    previous_handlers = {
        sig: signal.signal(sig, request_shutdown)
        for sig in (signal.SIGINT, signal.SIGTERM)
    }
    handlers_installed = True
    try:
        old_mask = signal.pthread_sigmask(
            signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM}
        )
        try:
            already_requested = (
                requested_signals[0]
                if requested_signals
                else _MAIN_SIGNAL_REQUESTS[0]
                if _MAIN_SIGNAL_REQUESTS
                else None
            )
            if already_requested is not None:
                _raise_harness_signal(already_requested)
            process = subprocess.Popen(
                command,
                cwd=cwd,
                env=env,
                start_new_session=True,
                preexec_fn=lambda: _restore_child_signal_mask(old_mask),
            )
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, old_mask)
        deadline = time.monotonic() + timeout
        while process.returncode is None and not requested_signals:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(command, timeout)
            try:
                process.wait(timeout=min(0.25, remaining))
            except subprocess.TimeoutExpired:
                continue
        if requested_signals:
            _stop_pytest_group(process)
            _raise_harness_signal(requested_signals[0])
        assert process is not None
        if _process_group_exists(process.pid):
            raise RuntimeError("pytest left child processes running; retaining owned PG roots")

        handoff_mask = signal.pthread_sigmask(
            signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM}
        )
        pending_signum = requested_signals[0] if requested_signals else None
        try:
            for sig, handler in previous_handlers.items():
                signal.signal(sig, handler)
            handlers_installed = False
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, handoff_mask)
        if pending_signum is not None:
            _raise_harness_signal(pending_signum)
        return process.returncode
    except subprocess.TimeoutExpired:
        if process is not None:
            _stop_pytest_group(process)
        raise subprocess.TimeoutExpired(command, timeout)
    except KeyboardInterrupt:
        if process is not None:
            _stop_pytest_group(process)
        raise
    except HarnessTerminated:
        if process is not None:
            _stop_pytest_group(process)
        raise
    finally:
        if handlers_installed:
            for sig, handler in previous_handlers.items():
                signal.signal(sig, handler)


def _raise_harness_signal(signum):
    if signum == signal.SIGINT:
        raise KeyboardInterrupt
    raise HarnessTerminated("test harness received SIGTERM")


def _process_group_exists(pgid):
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _stop_pytest_group(process):
    """Stop pytest; escalate only while its unreaped leader still proves group ownership."""
    if process.returncode is not None:
        if _process_group_exists(process.pid):
            raise RuntimeError("pytest leader was reaped; preserving owned PG roots")
        return
    previous_handlers = {
        sig: signal.signal(sig, signal.SIG_IGN)
        for sig in (signal.SIGINT, signal.SIGTERM)
    }
    try:
        for sig, grace in ((signal.SIGINT, 20), (signal.SIGTERM, 10), (signal.SIGKILL, 5)):
            try:
                os.killpg(process.pid, sig)
            except ProcessLookupError:
                process.wait()
                return
            try:
                process.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                continue
            if _process_group_exists(process.pid):
                raise RuntimeError(
                    "pytest leader exited but its process group remains; preserving owned PG roots"
                )
            return
        raise RuntimeError("pytest leader did not stop; retaining owned PG roots")
    finally:
        for sig, handler in previous_handlers.items():
            signal.signal(sig, handler)


def _owned_e2e_roots(parent):
    """Validate the runner's private e2e parent and direct marked children."""
    parent = Path(parent)
    root = parent.parent
    root_info = root.lstat()
    root_marker_info = (root / "DEV002_TEST_CLUSTER").lstat()
    parent_info = parent.lstat()
    marker = parent / "DEV042_E2E_PARENT"
    marker_info = marker.lstat()
    if (
        parent.name != "e2e"
        or not root.name.startswith("vka-pg-")
        or root.parent != _pg_test_temp_parent()
        or root_info.st_uid != os.getuid()
        or not stat.S_ISDIR(root_info.st_mode)
        or stat.S_IMODE(root_info.st_mode) != 0o700
        or root_marker_info.st_uid != os.getuid()
        or not stat.S_ISREG(root_marker_info.st_mode)
        or stat.S_IMODE(root_marker_info.st_mode) != 0o600
        or root_marker_info.st_size != 0
        or parent_info.st_uid != os.getuid()
        or not stat.S_ISDIR(parent_info.st_mode)
        or stat.S_IMODE(parent_info.st_mode) != 0o700
        or marker_info.st_uid != os.getuid()
        or not stat.S_ISREG(marker_info.st_mode)
        or stat.S_IMODE(marker_info.st_mode) != 0o600
        or marker_info.st_size != 0
    ):
        raise RuntimeError("DEV042 e2e parent ownership is unknown; preserving PG test root")

    children = []
    for child in parent.iterdir():
        if child.name == "DEV042_E2E_PARENT":
            continue
        info = child.lstat()
        child_marker = child / "DEV042_E2E_ROOTS"
        marker_info = child_marker.lstat()
        if (
            child.parent != parent
            or not child.name.startswith("e-")
            or info.st_uid != os.getuid()
            or not stat.S_ISDIR(info.st_mode)
            or stat.S_IMODE(info.st_mode) != 0o700
            or marker_info.st_uid != os.getuid()
            or not stat.S_ISREG(marker_info.st_mode)
            or stat.S_IMODE(marker_info.st_mode) != 0o600
            or marker_info.st_size != 0
        ):
            raise RuntimeError("DEV042 e2e child ownership is unknown; preserving PG test root")
        for path in child.rglob("*"):
            if path.is_symlink():
                raise RuntimeError("DEV042 e2e root contains a symlink; preserving PG test root")
        children.append(child)
    return children


def _cleanup_owned_e2e_roots(parent):
    """Remove the marked parent only after fixtures removed every e2e child root."""
    parent_marker = Path(parent) / "DEV042_E2E_PARENT"
    children = _owned_e2e_roots(parent)
    if children:
        raise RuntimeError("DEV042 fixture left owned roots; preserving them for recovery")
    parent_marker.unlink()
    parent.rmdir()


def _run_main() -> int:
    parser = argparse.ArgumentParser(description="Disposable PG17 integration verification")
    parser.add_argument("--vector-batch", type=Path)
    parser.add_argument("--vector-report", type=Path)
    parser.add_argument("--lifecycle-report", type=Path)
    parser.add_argument("--import-report", type=Path)
    parser.add_argument("--http-import-report", type=Path)
    parser.add_argument("--search-report", type=Path)
    parser.add_argument("--source-report", type=Path)
    parser.add_argument("--scenario-report", type=Path)
    parser.add_argument("--hybrid-report", type=Path)
    parser.add_argument("--hybrid-quality-report", type=Path)
    parser.add_argument("--model-root", type=Path)
    parser.add_argument("--assets", type=Path)
    parser.add_argument("--import-smoke-only", action="store_true")
    parser.add_argument("--pytest-k", help="pytest -k expression for integration selection")
    parser.add_argument(
        "--pytest-node",
        help="one exact tests/integration pytest node ID (cannot combine with --pytest-k)",
    )
    parser.add_argument(
        "--pytest-timeout",
        type=int,
        default=180,
        help="maximum seconds for the integration pytest subprocess (default: 180)",
    )
    args = parser.parse_args()
    if args.pytest_timeout <= 0:
        parser.error("--pytest-timeout must be positive")
    if args.pytest_k and args.pytest_node:
        parser.error("--pytest-k and --pytest-node cannot be combined")
    if args.pytest_node:
        node_path, separator, selector = args.pytest_node.partition("::")
        candidate = (ROOT / node_path).resolve()
        integration_root = (ROOT / "tests/integration").resolve()
        if (
            not separator
            or not selector
            or not candidate.is_file()
            or not candidate.is_relative_to(integration_root)
        ):
            parser.error("--pytest-node must identify a file under tests/integration and a node")
    modes = (
        args.scenario_report,
        args.import_report,
        args.http_import_report,
        args.search_report,
        args.hybrid_report,
        args.source_report,
    )
    if sum(bool(p) for p in modes) > 1:
        parser.error("choose CLI import, HTTP import or HTTP search smoke")
    import_report = (
        args.scenario_report
        or args.source_report
        or args.hybrid_report
        or args.search_report
        or args.http_import_report
        or args.import_report
    )
    if args.hybrid_quality_report and (not args.vector_batch or not args.vector_report):
        parser.error("hybrid quality requires frozen vector batch and vector report")
    if args.hybrid_quality_report and (
        args.hybrid_quality_report.exists() or args.hybrid_quality_report.is_symlink()
    ):
        parser.error("hybrid quality report must be new")
    if args.import_smoke_only and (not import_report or args.vector_batch or args.lifecycle_report):
        parser.error("import-smoke-only requires import report and excludes other smoke modes")
    if bool(import_report) != bool(args.model_root) or bool(import_report) != bool(args.assets):
        parser.error("import report, local model root and assets must be supplied together")
    if import_report and (import_report.exists() or import_report.is_symlink()):
        parser.error("import report must be new")
    if bool(args.vector_batch) != bool(args.vector_report):
        parser.error("vector batch and report must be supplied together")
    if args.vector_report and (args.vector_report.exists() or args.vector_report.is_symlink()):
        parser.error("vector report must be new")
    if args.lifecycle_report and not args.vector_batch:
        parser.error("lifecycle report requires a frozen vector batch and vector report")
    if args.lifecycle_report and (
        args.lifecycle_report.exists() or args.lifecycle_report.is_symlink()
    ):
        parser.error("lifecycle report must be new")
    required = {name: shutil.which(name) for name in ("initdb", "pg_ctl", "postgres")}
    if not all(required.values()):
        print("PostgreSQL 17 binaries are required; no service will be installed.", file=sys.stderr)
        return 2
    version = subprocess.check_output([required["postgres"], "--version"], text=True).strip()
    if " 17." not in version:
        print("This integration baseline requires PostgreSQL 17.", file=sys.stderr)
        return 2
    root = Path(tempfile.mkdtemp(prefix="vka-pg-", dir=_pg_test_temp_parent()))
    os.chmod(root, 0o700)
    data, sock, log = root / "data", root / "socket", root / "postgres.log"
    sock.mkdir(mode=0o700)
    (root / "DEV002_TEST_CLUSTER").touch(mode=0o600)
    e2e_parent = root / "e2e"
    e2e_parent.mkdir(mode=0o700)
    (e2e_parent / "DEV042_E2E_PARENT").touch(mode=0o600)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("VKA_", "PG"))}
    env.pop("PYTHONPATH", None)
    started = False
    preserve_root = False
    stage = "cluster_init"
    try:
        _check_main_signal()
        subprocess.run(
            [
                required["initdb"],
                "-D",
                str(data),
                "-U",
                "vka_test",
                "-A",
                "trust",
                "--no-locale",
                "-E",
                "UTF8",
            ],
            env=env,
            check=True,
            capture_output=True,
            timeout=60,
        )
        _check_main_signal()
        # No TCP endpoint; 0700 parent and socket permissions isolate the trust-only test role.
        with (data / "postgresql.conf").open("a") as f:
            f.write(f"\nlisten_addresses = ''\nunix_socket_directories = '{sock}'\n")
            f.write("unix_socket_permissions = 0700\nmax_connections = 30\n")
        subprocess.run(
            [required["pg_ctl"], "-D", str(data), "-l", str(log), "-w", "start"],
            env=env,
            check=True,
            capture_output=True,
            timeout=30,
        )
        started = True
        _check_main_signal()
        env["PGTEST_DSN"] = f"host={sock} user=vka_test dbname=postgres connect_timeout=3"
        env["PGTEST_CLUSTER_ROOT"] = str(root)
        env["PGTEST_E2E_PARENT"] = str(e2e_parent)
        print(f"Isolated {version}; private Unix socket, no TCP", flush=True)
        if not args.import_smoke_only:
            stage = "pg_regression"
            pytest_target = args.pytest_node or "tests/integration"
            pytest_command = [sys.executable, "-m", "pytest", pytest_target, "-ra"]
            if args.pytest_k:
                pytest_command.extend(("-k", args.pytest_k))
            try:
                returncode = _run_pytest(
                    pytest_command,
                    cwd=ROOT,
                    env=env,
                    timeout=args.pytest_timeout,
                )
                _check_main_signal()
            except (
                subprocess.TimeoutExpired,
                RuntimeError,
                KeyboardInterrupt,
                HarnessTerminated,
            ):
                _save_import_failure(import_report, stage)
                preserve_root = True
                print(
                    "Preserving owned PG test root after pytest did not complete cleanly: "
                    f"{root}",
                    file=sys.stderr,
                )
                raise
            if returncode:
                preserve_root = True
                print(
                    f"Preserving owned PG test root after pytest failure ({returncode}): {root}",
                    file=sys.stderr,
                )
                _save_import_failure(import_report, stage)
                return returncode
        else:
            print("SKIP: PG regression; explicit real import smoke only", flush=True)

        _check_main_signal()
        from vka_core.queue import QueueRepository

        stage = "queue_prepare"
        repo = QueueRepository(env["PGTEST_DSN"])
        repo.migrate()
        task = repo.enqueue("restart-" + uuid4().hex)
        before = repo.events(task["id"])
        vector_state = None
        if args.vector_batch:
            from vector_smoke import prepare

            vector_state = prepare(env["PGTEST_DSN"], args.vector_batch)
        if args.hybrid_quality_report:
            from hybrid_quality import evaluate
            from vka_core.vector_cli import write_new

            stage = "hybrid_quality"
            write_new(args.hybrid_quality_report, evaluate(env["PGTEST_DSN"], args.vector_batch))
        index_state = None
        if args.lifecycle_report:
            from index_smoke import prepare as prepare_index

            index_state = prepare_index(env["PGTEST_DSN"], args.vector_batch)
        import_state = None
        if import_report:
            stage = (
                "scenario_prepare"
                if args.scenario_report
                else "source_prepare"
                if args.source_report
                else "hybrid_prepare"
                if args.hybrid_report
                else "search_prepare"
                if args.search_report
                else "http_prepare"
                if args.http_import_report
                else "import_prepare"
            )
            if args.scenario_report:
                from scenario_smoke import prepare as prepare_import
            elif args.source_report:
                from source_smoke import prepare as prepare_import
            elif args.hybrid_report:
                from hybrid_smoke import prepare as prepare_import
            elif args.search_report:
                from search_smoke import prepare as prepare_import
            elif args.http_import_report:
                from http_import_smoke import prepare as prepare_import
            else:
                from import_smoke import prepare as prepare_import

            import_state = prepare_import(env["PGTEST_DSN"])
        stage = "pg_restart"
        _check_main_signal()
        subprocess.run(
            [required["pg_ctl"], "-D", str(data), "-m", "fast", "-w", "restart", "-l", str(log)],
            env=env,
            check=True,
            capture_output=True,
            timeout=30,
        )
        _check_main_signal()
        after = QueueRepository(env["PGTEST_DSN"])
        if after.get(task["id"])["state"] != "queued" or after.events(task["id"]) != before:
            raise RuntimeError("restart changed queued task or events")
        print("PASS: restart retained queued task and stable event IDs", flush=True)
        if vector_state is not None:
            from vector_smoke import after_restart
            from vka_core.vector_cli import write_new

            report = after_restart(env["PGTEST_DSN"], vector_state)
            write_new(args.vector_report, report)
            print(
                "PASS: real vectors, cosine rankings, restart, deletion and late-write fencing",
                flush=True,
            )
        if index_state is not None:
            from index_smoke import after_restart as index_after_restart

            write_new(args.lifecycle_report, index_after_restart(env["PGTEST_DSN"], index_state))
            print(
                "PASS: real-vector index switching, pinned readers, restart and deletion",
                flush=True,
            )
        if import_state is not None:
            stage = (
                "scenario_after_restart"
                if args.scenario_report
                else "source_after_restart"
                if args.source_report
                else "hybrid_after_restart"
                if args.hybrid_report
                else "search_after_restart"
                if args.search_report
                else "http_after_restart"
                if args.http_import_report
                else "import_after_restart"
            )
            if args.scenario_report:
                from scenario_smoke import after_restart as finish_import
            elif args.source_report:
                from source_smoke import after_restart as finish_import
            elif args.hybrid_report:
                from hybrid_smoke import after_restart as finish_import
            elif args.search_report:
                from search_smoke import after_restart as finish_import
            elif args.http_import_report:
                from http_import_smoke import after_restart as finish_import
            else:
                from import_smoke import after_restart as finish_import
            from vka_core.vector_cli import write_new

            def restart_import_cluster():
                subprocess.run(
                    [
                        required["pg_ctl"],
                        "-D",
                        str(data),
                        "-m",
                        "fast",
                        "-w",
                        "restart",
                        "-l",
                        str(log),
                    ],
                    env=env,
                    check=True,
                    capture_output=True,
                    timeout=30,
                )

            report = finish_import(
                env["PGTEST_DSN"],
                import_state,
                args.model_root.resolve(),
                args.assets.resolve(),
                restart_import_cluster,
            )
            write_new(import_report, report)
            if report["status"] != "passed":
                raise RuntimeError("real import verification failed; see saved report")
            print(
                "PASS: synthetic scenario engineering checks; quality limits in report"
                if args.scenario_report
                else "PASS: durable import, supervised CPU encoding, two PG restarts and search",
                flush=True,
            )
        _check_main_signal()
        return 0
    except BaseException:
        _save_import_failure(import_report, stage)
        raise
    finally:
        # Preserve fixture roots unless their own teardown removed them; always stop our PG.
        try:
            if not preserve_root:
                _cleanup_owned_e2e_roots(e2e_parent)
        except Exception:
            preserve_root = True
            print(
                f"Preserving owned PG test root after e2e cleanup failure: {root}",
                file=sys.stderr,
            )
            raise
        finally:
            if started or (data / "postmaster.pid").exists():
                stopped = subprocess.run(
                    [required["pg_ctl"], "-D", str(data), "-m", "fast", "-w", "stop"],
                    env=env,
                    capture_output=True,
                    timeout=30,
                )
                if stopped.returncode:
                    preserve_root = True
                    raise RuntimeError(f"Test cluster stop failed; retained for recovery: {root}")
            if not preserve_root:
                shutil.rmtree(root)
            else:
                print(f"Preserved owned PG test root for recovery: {root}", file=sys.stderr)


def main() -> int:
    """Keep cancellation controlled until the owned PostgreSQL cluster is stopped."""
    _MAIN_SIGNAL_REQUESTS.clear()
    signals = (signal.SIGINT, signal.SIGTERM)
    previous_handlers = {sig: signal.signal(sig, _record_main_signal) for sig in signals}
    handlers_installed = True
    try:
        try:
            result = _run_main()
        except KeyboardInterrupt:
            result = 130
        except HarnessTerminated:
            result = 143
        handoff_mask = signal.pthread_sigmask(signal.SIG_BLOCK, signals)
        try:
            eligible = tuple(sig for sig in signals if sig not in handoff_mask)
            recorded = set(_MAIN_SIGNAL_REQUESTS).intersection(eligible)
            pending = set(signal.sigpending()).intersection(eligible)
            pending_signum = next((sig for sig in signals if sig in recorded | pending), None)
            if pending_signum is not None:
                result = 130 if pending_signum == signal.SIGINT else 143
            for sig in signals:
                if sig in pending:
                    signal.sigwait({sig})
            for sig, handler in previous_handlers.items():
                signal.signal(sig, handler)
            handlers_installed = False
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, handoff_mask)
        return result
    finally:
        if handlers_installed:
            for sig, handler in previous_handlers.items():
                signal.signal(sig, handler)


if __name__ == "__main__":
    raise SystemExit(main())

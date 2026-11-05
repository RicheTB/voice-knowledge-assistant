"""Run real PG tests in a disposable, private Unix-socket-only PostgreSQL 17 cluster."""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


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


def main() -> int:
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
    args = parser.parse_args()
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
    root = Path(tempfile.mkdtemp(prefix="vka-pg-", dir="/private/tmp"))
    os.chmod(root, 0o700)
    data, sock, log = root / "data", root / "socket", root / "postgres.log"
    sock.mkdir(mode=0o700)
    (root / "DEV002_TEST_CLUSTER").touch(mode=0o600)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("VKA_", "PG"))}
    env.pop("PYTHONPATH", None)
    started = False
    stage = "cluster_init"
    try:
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
        env["PGTEST_DSN"] = f"host={sock} user=vka_test dbname=postgres connect_timeout=3"
        env["PGTEST_CLUSTER_ROOT"] = str(root)
        print(f"Isolated {version}; private Unix socket, no TCP", flush=True)
        if not args.import_smoke_only:
            stage = "pg_regression"
            tests = subprocess.run(
                [sys.executable, "-m", "pytest", "tests/integration", "-ra"],
                cwd=ROOT,
                env=env,
                timeout=180,
            )
            if tests.returncode:
                _save_import_failure(import_report, stage)
                return tests.returncode
        else:
            print("SKIP: PG regression; explicit real import smoke only", flush=True)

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
        subprocess.run(
            [required["pg_ctl"], "-D", str(data), "-m", "fast", "-w", "restart", "-l", str(log)],
            env=env,
            check=True,
            capture_output=True,
            timeout=30,
        )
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
        return 0
    except BaseException:
        _save_import_failure(import_report, stage)
        raise
    finally:
        # Never remove an active cluster if stop fails. Only this script's fresh directory is owned.
        if started or (data / "postmaster.pid").exists():
            stopped = subprocess.run(
                [required["pg_ctl"], "-D", str(data), "-m", "fast", "-w", "stop"],
                env=env,
                capture_output=True,
                timeout=30,
            )
            if stopped.returncode:
                raise RuntimeError(f"Test cluster stop failed; retained for recovery: {root}")
        shutil.rmtree(root)


if __name__ == "__main__":
    raise SystemExit(main())

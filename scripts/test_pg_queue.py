"""Run real PG tests in a disposable, private Unix-socket-only PostgreSQL 17 cluster."""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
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
        tests = subprocess.run(
            [sys.executable, "-m", "pytest", "tests/integration", "-ra"],
            cwd=ROOT,
            env=env,
            timeout=180,
        )
        if tests.returncode:
            return tests.returncode

        from vka_core.queue import QueueRepository

        repo = QueueRepository(env["PGTEST_DSN"])
        repo.migrate()
        task = repo.enqueue("restart-" + uuid4().hex)
        before = repo.events(task["id"])
        subprocess.run(
            [required["pg_ctl"], "-D", str(data), "-m", "fast", "-w", "restart", "-l", str(log)],
            env=env,
            check=True,
            capture_output=True,
            timeout=30,
        )
        after = QueueRepository(env["PGTEST_DSN"])
        assert after.get(task["id"])["state"] == "queued"
        assert after.events(task["id"]) == before
        print("PASS: restart retained queued task and stable event IDs", flush=True)
        return 0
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

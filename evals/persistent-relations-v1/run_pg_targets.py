"""Run explicitly selected integration tests in a disposable PostgreSQL 17 cluster."""

import argparse
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pg-bin", type=Path, default=Path("/opt/homebrew/opt/postgresql@17/bin"))
    parser.add_argument("--python", type=Path, default=Path(".venv/bin/python"))
    parser.add_argument("targets", nargs="+", help="explicit tests/integration pytest node IDs")
    args = parser.parse_args()
    if any(not target.startswith("tests/integration/") for target in args.targets):
        parser.error("only explicit integration test node IDs are accepted")

    pg = args.pg_bin.resolve(strict=True)
    # Keep .venv/bin/python as the invoked path; resolving its symlink can lose venv discovery.
    python = args.python if args.python.is_absolute() else Path.cwd() / args.python
    if not python.is_file():
        parser.error("Python executable not found")
    root = Path(tempfile.mkdtemp(prefix="vka-pg-", dir="/private/tmp"))
    os.chmod(root, 0o700)
    data, sock, log = root / "data", root / "socket", root / "postgres.log"
    sock.mkdir(mode=0o700)
    (root / "DEV002_TEST_CLUSTER").touch(mode=0o600)
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith(("VKA_", "PG"))
    }
    env.pop("PYTHONPATH", None)
    started = False
    try:
        version = subprocess.check_output([pg / "postgres", "--version"], text=True).strip()
        if " 17." not in version:
            raise RuntimeError("PostgreSQL 17 required")
        subprocess.run(
            [
                pg / "initdb",
                "-D",
                data,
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
        with (data / "postgresql.conf").open("a") as stream:
            stream.write(f"\nlisten_addresses = ''\nunix_socket_directories = '{sock}'\n")
            stream.write("unix_socket_permissions = 0700\nmax_connections = 30\n")
        subprocess.run(
            [pg / "pg_ctl", "-D", data, "-l", log, "-w", "start"],
            env=env,
            check=True,
            capture_output=True,
            timeout=30,
        )
        started = True
        env["PGTEST_DSN"] = f"host={sock} user=vka_test dbname=postgres connect_timeout=3"
        env["PGTEST_CLUSTER_ROOT"] = str(root)
        print(f"Isolated {version}; private Unix socket, no TCP", flush=True)
        subprocess.run(
            [python, "-m", "pytest", *args.targets, "-q"],
            cwd=Path.cwd(),
            env=env,
            check=True,
            timeout=180,
        )
    finally:
        if started or (data / "postmaster.pid").exists():
            stopped = subprocess.run(
                [pg / "pg_ctl", "-D", data, "-m", "fast", "-w", "stop"],
                env=env,
                capture_output=True,
                timeout=30,
            )
            if stopped.returncode:
                raise RuntimeError(f"Scratch cluster stop failed; retained at {root}")
        if (
            (root / "DEV002_TEST_CLUSTER").is_file()
            and root.name.startswith("vka-pg-")
            and root.parent == Path("/private/tmp")
        ):
            shutil.rmtree(root)


if __name__ == "__main__":
    main()

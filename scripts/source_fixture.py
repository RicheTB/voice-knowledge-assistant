"""Owned, disposable real PG/API fixture for browser verification.

Prints only a private control-file path; credentials never go to stdout.
Commands: collect, worker, restart, stop. Synthetic uploads, actual parser and BGE.
The control file and synthetic uploads disappear on graceful shutdown.
"""

import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from http_import_smoke import local_api
from import_smoke import TEXTS, _run_worker
from source_smoke import _collect, _pdf
from vka_core.source_jobs import SourceRepository


def migrate_owned(dsn):
    # libpq also consults its process environment when a DSN omits options.
    # No inherited hostaddr/service/port may redirect this scratch migration.
    inherited = {k: v for k, v in os.environ.items() if k.upper().startswith("PG")}
    try:
        for key in inherited:
            os.environ.pop(key)
        SourceRepository(dsn).migrate()
    finally:
        os.environ.update(inherited)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-root", required=True, type=Path)
    parser.add_argument("--assets", required=True, type=Path)
    parser.add_argument("--web-dist", required=True, type=Path)
    args = parser.parse_args()
    for path in (args.model_root, args.assets, args.web_dist):
        if not path.is_absolute() or not path.exists():
            parser.error("existing absolute fixture paths required")
    bins = {name: shutil.which(name) for name in ("initdb", "pg_ctl", "postgres")}
    if not all(bins.values()) or " 17." not in subprocess.check_output(
        [bins["postgres"], "--version"], text=True
    ):
        parser.error("existing PostgreSQL 17 required")
    root = Path(tempfile.mkdtemp(prefix="vka-pg-", dir="/private/tmp"))
    root.chmod(0o700)
    data, sock = root / "data", root / "socket"
    sock.mkdir(mode=0o700)
    (root / "DEV002_TEST_CLUSTER").touch(mode=0o600)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("VKA_", "PG"))}
    env.pop("PYTHONPATH", None)
    started = False

    def pg(*command):
        subprocess.run(
            [bins["pg_ctl"], "-D", str(data), *command],
            env=env,
            capture_output=True,
            check=True,
            timeout=30,
        )

    try:
        subprocess.run(
            [
                bins["initdb"],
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
            capture_output=True,
            check=True,
            timeout=60,
        )
        with (data / "postgresql.conf").open("a") as f:
            f.write(f"\nlisten_addresses=''\nunix_socket_directories='{sock}'\n")
            f.write("unix_socket_permissions=0700\nmax_connections=30\n")
        pg("-l", str(root / "pg.log"), "-w", "start")
        started = True
        dsn = f"host={sock} user=vka_test dbname=postgres connect_timeout=3"
        migrate_owned(dsn)
        upload_dir = root / "synthetic"
        upload_dir.mkdir(mode=0o700)
        for name, body in TEXTS.items():
            path = upload_dir / (name + ".txt")
            path.write_text(body)
            path.chmod(0o600)
        pdf = upload_dir / "postgres.pdf"
        pdf.write_bytes(_pdf())
        pdf.chmod(0o600)
        html = upload_dir / "redis.html"
        html.write_text("<title>合成缓存说明</title><p>" + TEXTS["redis"] + "</p>")
        html.chmod(0o600)
        token = secrets.token_urlsafe(32)
        with local_api(
            dsn,
            model_root=args.model_root,
            assets=args.assets,
            web_dist=args.web_dist,
            token=token,
            sources=True,
        ) as c:
            control = root / "control.json"
            with control.open("x") as f:
                os.chmod(control, 0o600)
                json.dump(
                    {
                        "url": str(c.base_url) + "/app/",
                        "token": token,
                        "dsn": dsn,
                        "uploads": [str(p) for p in sorted(upload_dir.iterdir())],
                    },
                    f,
                )
            print(json.dumps({"control_file": str(control)}), flush=True)
            for line in sys.stdin:
                command = line.strip()
                if command == "stop":
                    break
                if command == "collect":
                    _collect(dsn)
                    print('{"collection":"processed"}', flush=True)
                elif command == "worker":
                    result = _run_worker(dsn, args.model_root, args.assets)
                    print(json.dumps({"worker": result}), flush=True)
                elif command == "restart":
                    pg("-m", "fast", "-w", "restart", "-l", str(root / "pg.log"))
                    print('{"pg_restart":"passed"}', flush=True)
                else:
                    print('{"error":"unknown fixture command"}', flush=True)
    finally:
        if started or (data / "postmaster.pid").exists():
            # A failed stop preserves all owned files for recovery.
            pg("-m", "fast", "-w", "stop")
        shutil.rmtree(root)


if __name__ == "__main__":
    main()

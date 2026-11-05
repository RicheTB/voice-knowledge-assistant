"""Reviewer-owned PG17 harness: private socket only; no model or network calls."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent


def main():
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("VKA_", "PG"))}
    env.pop("PYTHONPATH", None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    binaries = {name: shutil.which(name) for name in ("initdb", "pg_ctl", "postgres")}
    assert all(binaries.values())
    version = subprocess.check_output([binaries["postgres"], "--version"], text=True).strip()
    assert " 17." in version
    root = Path(tempfile.mkdtemp(prefix="vka-pg-review019-", dir="/private/tmp"))
    os.chmod(root, 0o700)
    sock, data = root / "socket", root / "data"
    sock.mkdir(mode=0o700)
    (root / "DEV002_TEST_CLUSTER").touch(mode=0o600)
    started = False
    try:
        subprocess.run([binaries["initdb"], "-D", str(data), "-U", "vka_test", "-A", "trust",
                        "--no-locale", "-E", "UTF8"], env=env, check=True,
                       capture_output=True, timeout=60)
        with (data / "postgresql.conf").open("a") as stream:
            stream.write(f"\nlisten_addresses=''\nunix_socket_directories='{sock}'\n"
                         "unix_socket_permissions=0700\nmax_connections=30\n")
        subprocess.run([binaries["pg_ctl"], "-D", str(data), "-l", str(root / "postgres.log"),
                        "-w", "start"], env=env, check=True, capture_output=True, timeout=30)
        started = True
        env["PGTEST_DSN"] = f"host={sock} user=vka_test dbname=postgres connect_timeout=3"
        env["PGTEST_CLUSTER_ROOT"] = str(root)
        args = sys.argv[1:] or [str(OUT / "test_independent_pg.py")]
        command = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-ra", *args]
        print(json.dumps({"postgres": version, "command": command, "tcp": False}), flush=True)
        return subprocess.run(command, cwd=ROOT, env=env, timeout=180).returncode
    except subprocess.CalledProcessError as exc:
        print((exc.stdout or b"").decode(errors="replace"), flush=True)
        print((exc.stderr or b"").decode(errors="replace"), flush=True)
        raise
    finally:
        if started:
            subprocess.run([binaries["pg_ctl"], "-D", str(data), "-m", "fast", "-w", "stop"],
                           env=env, check=True, capture_output=True, timeout=30)
        shutil.rmtree(root)


if __name__ == "__main__":
    raise SystemExit(main())

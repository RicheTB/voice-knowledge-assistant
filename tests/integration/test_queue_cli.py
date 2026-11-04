import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4


def run_command(pg_dsn, tmp_path, command, *args):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("VKA_")}
    env.pop("PYTHONPATH", None)
    env["VKA_DATABASE_URL"] = pg_dsn
    return subprocess.run(
        [str(Path(sys.executable).parent / command), *args],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=10,
    )


def test_installed_cli_worker_persistent_cycle(pg_dsn, tmp_path):
    result = run_command(pg_dsn, tmp_path, "vka-queue", "migrate")
    assert result.returncode == 0, result.stderr
    result = run_command(pg_dsn, tmp_path, "vka-queue", "enqueue", "--key", "cli-" + uuid4().hex)
    assert result.returncode == 0, result.stderr
    task = json.loads(result.stdout)
    result = run_command(pg_dsn, tmp_path, "vka-worker", "--queue", "--once")
    assert result.returncode == 0, result.stderr
    result = run_command(pg_dsn, tmp_path, "vka-queue", "get", task["id"])
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["state"] == "succeeded"
    result = run_command(pg_dsn, tmp_path, "vka-queue", "events", task["id"])
    assert result.returncode == 0, result.stderr
    assert len(json.loads(result.stdout)) == 3  # queued, running, succeeded


def test_no_automatic_migration_or_success_on_missing_schema(pg_dsn, tmp_path):
    result = run_command(pg_dsn, tmp_path, "vka-worker", "--queue", "--once")
    assert result.returncode == 2
    assert pg_dsn not in result.stderr
    assert "Traceback" not in result.stderr

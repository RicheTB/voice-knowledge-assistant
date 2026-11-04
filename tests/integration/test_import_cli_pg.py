"""Actual CLI receipt recovery and broken stdout against isolated PG."""

import json
import os
import subprocess
import sys
from pathlib import Path

from vka_core.import_jobs import ImportRepository


def invoke(pg_dsn, tmp_path, *args, broken=False):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("VKA_", "PG"))}
    env["VKA_DATABASE_URL"] = pg_dsn
    reader = writer = None
    if broken:
        reader, writer = os.pipe()
        os.close(reader)
    try:
        return subprocess.run(
            [sys.executable, "-m", "vka_core.import_cli", *map(str, args)],
            cwd=tmp_path,
            env=env,
            stdout=writer if broken else subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
        )
    finally:
        if writer is not None:
            os.close(writer)


def test_real_cli_idempotency_cancel_and_stdout_failure(pg_dsn, tmp_path):
    migration = invoke(pg_dsn, tmp_path, "migrate", "--output", "migration.json")
    assert migration.returncode == 0 and migration.stdout == migration.stderr == ""
    path = tmp_path / "a.txt"
    path.write_text("实际CLI合成文本")
    Path("manifest.json").write_text(
        json.dumps({"documents": [{"source_id": "a", "path": str(path)}]})
    )
    args = [
        "submit",
        "--owner-id",
        "o",
        "--scope-id",
        "s",
        "--key",
        "first",
        "--manifest",
        "manifest.json",
    ]
    submitted = invoke(pg_dsn, tmp_path, *args, "--output", "one.json", broken=True)
    assert submitted.returncode == 0 and submitted.stderr == ""
    receipt = json.loads(Path("one.json").read_text())
    assert invoke(pg_dsn, tmp_path, *args, "--output", "two.json").returncode == 0
    assert json.loads(Path("two.json").read_text()) == receipt
    context = ["--owner-id", "o", "--scope-id", "s", "--task-id", receipt["task_id"]]
    assert (
        invoke(pg_dsn, tmp_path, "get", *context, "--output", "status.json", broken=True).returncode
        == 0
    )
    assert json.loads(Path("status.json").read_text()) == {"job": receipt}
    assert invoke(pg_dsn, tmp_path, "cancel", *context, "--output", "cancel.json").returncode == 0
    assert json.loads(Path("cancel.json").read_text()) == {"cancelled": True}
    assert ImportRepository(pg_dsn).claim_import("worker") is None


def test_real_missing_receipt_after_commit_recovers_same_task(pg_dsn, tmp_path):
    repo = ImportRepository(pg_dsn)
    repo.migrate()
    path = tmp_path / "a.txt"
    path.write_text("丢失回执恢复合成数据")
    Path("manifest.json").write_text(
        json.dumps({"documents": [{"source_id": "a", "path": str(path)}]})
    )
    args = [
        "submit",
        "--owner-id",
        "o",
        "--scope-id",
        "s",
        "--key",
        "first",
        "--manifest",
        "manifest.json",
    ]
    failed = invoke(pg_dsn, tmp_path, *args, "--output", "missing/receipt.json")
    assert failed.returncode == 3 and "write committed" in failed.stderr
    assert invoke(pg_dsn, tmp_path, *args, "--output", "recovered.json").returncode == 0
    receipt = json.loads(Path("recovered.json").read_text())
    claim = repo.claim_import("worker")
    assert str(claim["id"]) == receipt["task_id"]
    assert repo.claim_import("worker") is None

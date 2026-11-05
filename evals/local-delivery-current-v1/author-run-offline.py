"""Record only the DEV024 author's offline suite and necessary privacy CLI cases."""

import datetime
import hashlib
import importlib.metadata
import json
import os
import platform
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
LABEL = sys.argv[1]
if not LABEL.isdecimal():
    raise SystemExit("numeric evidence attempt required")
PREFIX = f"author-validation-{LABEL}"
RECEIPT = OUT / f"{PREFIX}.json"
if RECEIPT.exists():
    raise SystemExit("existing evidence must not be overwritten")

SOURCES = [
    "AGENTS.md",
    "CONTRIBUTING.md",
    "docs/tasks/DEV-024.md",
    "scripts/local_mvp.py",
    "scripts/pg_snapshot.py",
    "packages/core/vka_core/privacy_cli.py",
    "packages/core/vka_core/privacy.py",
    "tests/conftest.py",
    "tests/test_privacy_cli.py",
    "tests/test_local_delivery_integration.py",
    "evals/local-delivery-current-v1/author-run-offline.py",
]
for folder in ("sql", "vector_sql", "chat_sql", "billing_sql"):
    SOURCES.extend(
        str(path.relative_to(ROOT))
        for path in sorted((ROOT / "packages/core/vka_core" / folder).glob("*.sql"))
    )


def hashes():
    return {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in SOURCES}


commands = [
    [
        ".venv/bin/python", "-B", "-m", "pytest", "-p", "no:cacheprovider", "-q",
        "tests/test_local_delivery_integration.py", "tests/test_privacy_cli.py",
        "--junitxml=" + str(OUT / f"{PREFIX}-pytest.xml"),
    ],
    [".venv/bin/ruff", "check", "--no-cache", "tests/test_local_delivery_integration.py"],
    [
        ".venv/bin/ruff", "format", "--check", "--no-cache",
        "tests/test_local_delivery_integration.py",
    ],
]
receipt = {
    "role": "DEV024 limited offline test author; not independent acceptance",
    "cwd": str(ROOT),
    "started_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    "python": platform.python_version(),
    "platform": platform.platform(),
    "dependencies": {
        name: importlib.metadata.version(name)
        for name in ("pytest", "psycopg", "pydantic-settings", "ruff")
    },
    "dispatch_reported_by_user": {"model": "gpt-6.1-sol", "reasoning_effort": "high"},
    "actual_runtime_model_id": None,
    "actual_runtime_invocation_id": None,
    "identity_limit": "No exact runtime model or invocation ID exposed; dispatch is not attestation.",
    "hashes_before": hashes(),
    "checks": [],
    "scope": {
        "real_postgresql": False,
        "real_process_or_signal_lifecycle": False,
        "legacy_local_mvp_tests_executed": False,
        "external_network_or_download": False,
        "repository_implementation_or_old_test_edits": False,
        "git_or_basic_memory_operations": False,
    },
}
environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
for index, command in enumerate(commands, 1):
    completed = subprocess.run(
        command, cwd=ROOT, env=environment, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True,
    )
    log = OUT / f"{PREFIX}-check-{index}.log"
    with log.open("x") as stream:
        stream.write(completed.stdout)
    receipt["checks"].append({
        "command": command, "exit_code": completed.returncode,
        "log": str(log.relative_to(ROOT)),
        "log_sha256": hashlib.sha256(log.read_bytes()).hexdigest(),
    })
    print(completed.stdout, end="")
receipt["hashes_after"] = hashes()
receipt["sources_stable_during_checks"] = receipt["hashes_before"] == receipt["hashes_after"]
receipt["finished_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
with RECEIPT.open("x") as stream:
    json.dump(receipt, stream, indent=2)
    stream.write("\n")
print("receipt:", RECEIPT)
raise SystemExit(int(any(check["exit_code"] for check in receipt["checks"])))

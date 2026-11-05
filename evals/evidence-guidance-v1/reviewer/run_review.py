"""Bounded independent review runner; writes evidence only beside this file."""
import datetime
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
env = os.environ.copy()
for key in list(env):
    if key.upper().startswith(("VKA_", "PG")) or key in ("PYTHONPATH", "PYTEST_ADDOPTS"):
        env.pop(key)
env.update(PYTHONDONTWRITEBYTECODE="1", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
env["PATH"] = "/opt/homebrew/opt/postgresql@17/bin:" + env["PATH"]
env["PYTHONPATH"] = os.pathsep.join(str(ROOT / p) for p in (
    "packages/core", "apps/api", "apps/worker", "tests", "tests/integration"))

def identity():
    tracked = subprocess.check_output(["git", "diff", "--name-only", "52308ff603bcec2bbca07af3b755135d7aa200bf"], cwd=ROOT, text=True).splitlines()
    extra = ["tests/test_evidence_guidance.py", "tests/integration/test_evidence_guidance_pg.py", "apps/client/src/evidence-guidance.test.tsx", "docs/tasks/DEV-018.md"]
    return {"head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "sha256": {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in sorted(set(tracked + extra)) if (ROOT / p).is_file()}}

mode = sys.argv[1]
if mode == "offline":
    files = ["test_evidence_guidance.py", "test_grounded_chat.py", "test_agent_runtime.py", "test_authorized_chat.py", "test_chat_store.py", "test_chat_routes.py", "test_chat_independent_core.py", "test_chat_cancel_settle.py", "test_billing.py", "test_followup_query.py"]
    command = [sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", *["tests/" + p for p in files]]
elif mode == "pg":
    env["PYTEST_ADDOPTS"] = "-q -p no:cacheprovider -k 'evidence_guidance or chat_http or chat_independent or chat_store or chat_stream or grounded_chat or followup_context or billing'"
    command = [sys.executable, "-B", "scripts/test_pg_queue.py"]
elif mode == "probe":
    env["PYTEST_ADDOPTS"] = "-q -s -p no:cacheprovider " + str(HERE / "test_reviewer_pg.py") + " -k reviewer"
    command = [sys.executable, "-B", "scripts/test_pg_queue.py"]
else:
    raise SystemExit("unknown mode")

record = {"command": command, "cwd": str(ROOT), "environment": {k: env[k] for k in ("PATH", "PYTHONPATH", "PYTHONDONTWRITEBYTECODE", "HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "PYTEST_ADDOPTS") if k in env}, "platform": platform.platform(), "python": sys.version, "packages": {p: importlib.metadata.version(p) for p in ("pytest", "pydantic", "psycopg", "openai-agents", "httpx")}, "start": datetime.datetime.now(datetime.timezone.utc).isoformat(), "source_before": identity()}
with (HERE / (mode + ".log")).open("w") as log:
    completed = subprocess.run(command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
record.update(exit_code=completed.returncode, end=datetime.datetime.now(datetime.timezone.utc).isoformat(), source_after=identity())
(HERE / (mode + ".json")).write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
print((HERE / (mode + ".log")).read_text())
raise SystemExit(completed.returncode)

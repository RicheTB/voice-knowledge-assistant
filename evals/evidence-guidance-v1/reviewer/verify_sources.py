"""Bind independently tested working-tree bytes to the final supplied commit."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASE = "52308ff603bcec2bbca07af3b755135d7aa200bf"
TARGET = "71421a3e621fa771abd64d7da9aba286149d2549"
commands = []

def command(argv):
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run(argv, cwd=ROOT, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    commands.append({"argv": argv, "cwd": str(ROOT), "exit_code": done.returncode, "output": done.stdout})
    return done

changed = command(["git", "diff", "--name-only", BASE, TARGET]).stdout.splitlines()
product = [p for p in changed if p.startswith(("apps/", "packages/", "scripts/", "tests/")) or p in ("pyproject.toml", "uv.lock")]
hashes = {}
for path in product:
    blob = subprocess.check_output(["git", "show", f"{TARGET}:{path}"], cwd=ROOT)
    hashes[path] = hashlib.sha256(blob).hexdigest()
    assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == hashes[path], path

tested = {}
for name in ("offline", "pg", "probe"):
    record = json.loads((HERE / (name + ".json")).read_text())
    for phase in ("source_before", "source_after"):
        prior = record[phase]["sha256"]
        mismatches = [p for p in product if prior.get(p) != hashes[p]]
        assert not mismatches, (name, phase, mismatches)
    tested[name] = {"exit_code": record["exit_code"], "all_changed_product_hashes_match_commit_before_and_after": True}
frontend = json.loads((HERE / "frontend.json").read_text())
assert all(hashes[p] == h for p, h in frontend["source_before"].items())
assert frontend["source_unchanged"]

historical = [p for p in changed if p.startswith("evals/") and not p.startswith("evals/evidence-guidance-v1/")]
assert historical == []
command(["git", "diff", "--check", BASE, TARGET])
assert command(["git", "diff", "--check", BASE, TARGET, "--", *product]).returncode == 0
assert command([str(ROOT / ".venv/bin/python"), "-B", "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", "tests/test_evidence_guidance.py"]).returncode == 0
command(["git", "status", "--short"])

report = {"timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(), "base": BASE, "reviewed_commit": TARGET, "product_sha256": hashes, "test_source_binding": tested, "frontend_matches_author_freeze_and_commit": True, "historical_eval_paths_changed": historical, "commands": commands}
(HERE / "source-verification.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
(HERE / "source-hashes.sha256").write_text("".join(f"{digest}  {path}\n" for path, digest in hashes.items()))
print(json.dumps({"commit": TARGET, "source_files": len(hashes), "all_tested_product_hashes_match": True, "historical_eval_paths_changed": historical, "checks": [{"argv": c["argv"], "exit_code": c["exit_code"]} for c in commands]}, indent=2))

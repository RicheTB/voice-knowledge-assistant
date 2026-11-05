"""Verify frozen frontend source and run tests/typecheck/build without install."""
from pathlib import Path
import datetime
import hashlib
import json
import os
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CLIENT = ROOT / "apps/client"
NODE = Path("/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin/node")
freeze = ROOT / "evals/evidence-guidance-v1/author/frontend-source-hashes.sha256"
expected = dict(line.split(None, 1)[::-1] for line in freeze.read_text().splitlines())

def hashes():
    return {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in expected}

env = os.environ.copy()
env["PATH"] = str(NODE.parent) + ":" + env["PATH"]
env["CI"] = "1"
record = {"cwd": str(CLIENT), "node": subprocess.check_output([str(NODE), "--version"], text=True).strip(), "freeze_file_sha256": hashlib.sha256(freeze.read_bytes()).hexdigest(), "source_before": hashes(), "environment": {k: env[k] for k in ("PATH", "CI")}, "commands": []}
assert record["source_before"] == expected, "frontend freeze mismatch"
commands = [
    [str(NODE), "node_modules/vitest/vitest.mjs", "run", "--configLoader", "runner", "--config", str(HERE / "frontend.config.mts"), "--no-cache", "--no-fsModuleCache"],
    [str(NODE), "node_modules/typescript/bin/tsc", "--noEmit"],
    [str(NODE), "node_modules/vite/bin/vite.js", "build", "--configLoader", "runner", "--config", str(HERE / "frontend.config.mts"), "--outDir", str(HERE / "frontend-dist")],
]
with (HERE / "frontend.log").open("w") as log:
    for command in commands:
        start = datetime.datetime.now(datetime.timezone.utc).isoformat()
        log.write("COMMAND " + json.dumps(command) + "\n")
        log.flush()
        done = subprocess.run(command, cwd=CLIENT, env=env, stdout=log, stderr=subprocess.STDOUT)
        record["commands"].append({"argv": command, "start": start, "end": datetime.datetime.now(datetime.timezone.utc).isoformat(), "exit_code": done.returncode})
        if done.returncode:
            break
record["source_after"] = hashes()
record["source_unchanged"] = record["source_after"] == record["source_before"]
dist = HERE / "frontend-dist"
if dist.exists():
    record["build_sha256"] = {str(p.relative_to(dist)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(dist.rglob("*")) if p.is_file()}
    shutil.rmtree(dist)
cache = HERE / "frontend-cache"
if cache.exists():
    shutil.rmtree(cache)
(HERE / "frontend.json").write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
print((HERE / "frontend.log").read_text())
assert record["source_unchanged"]
raise SystemExit(record["commands"][-1]["exit_code"])

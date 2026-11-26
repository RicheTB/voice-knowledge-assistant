"""Run the isolated evaluator with an external RSS and wall-clock watchdog (POSIX)."""

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def host_swap() -> str | None:
    if platform.system() != "Darwin":
        return None
    result = subprocess.run(
        ["/usr/sbin/sysctl", "-n", "vm.swapusage"], capture_output=True, text=True, timeout=3
    )
    if result.returncode != 0 or not result.stdout.strip():
        raise ValueError("host swap observation failed")
    return result.stdout.strip()


def observation(function, errors: list[str], label: str):
    try:
        return function()
    except (OSError, ValueError, subprocess.SubprocessError):
        errors.append(label)
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Supervised local BGE-M3 benchmark")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--watch-output", type=Path, required=True)
    parser.add_argument("--model-root", type=Path, default=ROOT / "models/bge-m3-5617a9f")
    parser.add_argument("--assets", type=Path, default=ROOT / "evals/bge-m3-cpu-v1/assets.json")
    parser.add_argument("--profile-id", default="bge-m3-5617a9f-onnx-fp32-cpu-v1")
    parser.add_argument("--precision", choices=("float32", "int8"), default="float32")
    parser.add_argument(
        "--expected-assets-sha256",
        default="f4579bbdb7975ed00c129827e5c7377d5678b1b088a50c79b14453cb2219de0b",
    )
    args = parser.parse_args()
    if args.precision == "int8":
        parser.error(
            "INT8 evaluation must use scripts/watch_dev063_candidate.py "
            "--bge-m3-int8 so the 9 GiB disk preflight and continuous disk guard run"
        )
    if args.output.resolve() == args.watch_output.resolve():
        parser.error("outputs must be distinct")
    for path in (args.output, args.watch_output):
        if path.exists() or path.is_symlink():
            parser.error("outputs must not exist")
    errors: list[str] = []
    before = observation(host_swap, errors, "swap_before")
    start = time.monotonic()
    record = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "wall_limit_seconds": 600,
        "rss_limit_bytes": 4 * 1024**3,
        "sample_interval_seconds": 0.25,
        "swap_before": before,
        "swap_scope": "host-wide, not attributable to this process",
        "disk_free_before": observation(
            lambda: shutil.disk_usage(ROOT).free, errors, "disk_before"
        ),
    }
    command = [
        sys.executable,
        "-m",
        "vka_core.embedding_eval",
        "--dataset",
        str(ROOT / "evals/chinese-smoke-v3/dataset.json"),
        "--assets",
        str(args.assets.absolute()),
        "--model-root",
        str(args.model_root.absolute()),
        "--output",
        str(args.output.absolute()),
        "--profile-id",
        args.profile_id,
        "--precision",
        args.precision,
        "--expected-assets-sha256",
        args.expected_assets_sha256,
    ]
    env = dict(
        os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", TOKENIZERS_PARALLELISM="false"
    )
    child = None
    maximum, reason = 0, "completed"
    try:
        child = subprocess.Popen(command, cwd=ROOT, env=env)
        while child.poll() is None:
            sample = subprocess.run(
                ["/bin/ps", "-o", "rss=", "-p", str(child.pid)],
                capture_output=True,
                text=True,
                timeout=2,
            )
            if (sample.returncode != 0 or not sample.stdout.strip()) and child.poll() is None:
                reason = "monitor_failed"
                break
            rss = int(sample.stdout.strip() or "0") * 1024
            maximum = max(maximum, rss)
            if rss > record["rss_limit_bytes"]:
                reason = "rss_limit_exceeded"
                break
            if time.monotonic() - start > record["wall_limit_seconds"]:
                reason = "wall_limit_exceeded"
                break
            time.sleep(0.25)
    except (OSError, ValueError, subprocess.SubprocessError):
        reason = "monitor_failed" if child is not None else "launch_failed"
    finally:
        if child is not None and child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
    exit_code = child.returncode if child is not None else None
    result_digest = None
    if exit_code == 0:
        result_digest = observation(
            lambda: hashlib.sha256(args.output.read_bytes()).hexdigest(), errors, "result_read"
        )
    if exit_code == 0 and result_digest is None and reason == "completed":
        reason = "missing_result"
    record.update(
        {
            "reason": reason if exit_code == 0 or reason != "completed" else "child_failed",
            "exit_code": exit_code,
            "wall_seconds": time.monotonic() - start,
            "sampled_peak_rss_bytes": maximum,
            "swap_after": observation(host_swap, errors, "swap_after"),
            "disk_free_after": observation(
                lambda: shutil.disk_usage(ROOT).free, errors, "disk_after"
            ),
            "result_sha256": result_digest,
            "observation_errors": errors,
        }
    )
    # A child can exit between polls; still enforce the complete observed wall time.
    record["wall_seconds"] = time.monotonic() - start
    if reason == "completed" and record["wall_seconds"] > record["wall_limit_seconds"]:
        reason = "wall_limit_exceeded"
        record["reason"] = reason
    with args.watch_output.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(record, indent=2) + "\n")
    print(json.dumps(record, indent=2))
    return 0 if exit_code == 0 and reason == "completed" else 2


if __name__ == "__main__":
    raise SystemExit(main())

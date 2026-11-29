"""Enforce local time/RSS limits and write a receipt for DEV-063 inference."""

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WALL_LIMIT_SECONDS = 600
RSS_LIMIT_BYTES = 4 * 1024**3
MIN_FREE_BYTES = 5 * 1024**3
SAMPLE_INTERVAL_SECONDS = 0.1


def sample_rss(pid: int) -> int:
    result = subprocess.run(
        ["/bin/ps", "-o", "rss=", "-p", str(pid)],
        capture_output=True,
        text=True,
        timeout=2,
        check=False,
    )
    if result.returncode != 0 or not result.stdout.strip():
        raise ValueError("process monitor failed")
    return int(result.stdout.strip()) * 1024


def sha256_file(path: Path) -> str | None:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as source:
            while chunk := source.read(1024**2):
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def result_peak_rss(path: Path) -> int | None:
    try:
        with path.open("r", encoding="utf-8") as handle:
            peak = json.load(handle)["measurement"]["peak_rss_bytes"]
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None
    return peak if type(peak) is int and peak >= 0 else None


def build_int8_command(dataset: Path, assets: Path, model_root: Path, output: Path) -> list[str]:
    return [
        sys.executable,
        "-m",
        "vka_core.embedding_eval",
        "--dataset",
        str(dataset.absolute()),
        "--assets",
        str(assets.absolute()),
        "--model-root",
        str(model_root.absolute()),
        "--output",
        str(output.absolute()),
        "--profile-id",
        "bge-m3-5617a9f-onnx-int8-cpu-dev063",
        "--precision",
        "int8",
        "--expected-assets-sha256",
        "2de903160eef39d0cf80f0e873752e175db958206487a2d01623f9450fcc7783",
    ]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--watch-output", type=Path, required=True)
    parser.add_argument("--cache-dir", type=Path)
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--bge-m3-int8", action="store_true")
    parser.add_argument("--model-root", type=Path)
    parser.add_argument("--assets", type=Path)
    parser.add_argument(
        "--candidate-dataset",
        choices=("v3", "v4", "v5"),
        help="frozen small/reranker dataset (defaults to v3)",
    )
    parser.add_argument(
        "--dataset", type=Path, help="INT8 evaluation dataset (defaults to frozen v3)"
    )
    args = parser.parse_args(argv)
    outputs = (args.output.absolute(), args.watch_output.absolute())
    if outputs[0] == outputs[1] or any(path.exists() or path.is_symlink() for path in outputs):
        parser.error("output paths must be distinct new files")
    if args.bge_m3_int8 and (args.mock or args.model_root is None or args.assets is None):
        parser.error("INT8 mode requires local model-root/assets and does not support --mock")
    if args.dataset is not None and not args.bge_m3_int8:
        parser.error("--dataset is supported only with --bge-m3-int8")
    if args.candidate_dataset is not None and args.bge_m3_int8:
        parser.error("--candidate-dataset is supported only with small/reranker evaluation")
    required_free = MIN_FREE_BYTES + RSS_LIMIT_BYTES if args.bge_m3_int8 else MIN_FREE_BYTES
    if shutil.disk_usage(ROOT).free < required_free:
        parser.error("insufficient disk reserve")

    if args.bge_m3_int8:
        dataset = args.dataset or ROOT / "evals/chinese-smoke-v3/dataset.json"
        if not dataset.is_file():
            parser.error("INT8 dataset must be an existing file")
        command = build_int8_command(dataset, args.assets, args.model_root, outputs[0])
    else:
        command = [
            sys.executable,
            str(ROOT / "scripts/benchmark_dev063_small_reranker.py"),
            "--output",
            str(outputs[0]),
        ]
        if args.candidate_dataset:
            command.extend(("--dataset", args.candidate_dataset))
        if args.cache_dir:
            command.extend(("--cache-dir", str(args.cache_dir.absolute())))
        if args.mock:
            command.append("--mock")
    env = dict(
        os.environ,
        PYTHONPATH=os.pathsep.join(
            [str(ROOT), str(ROOT / "packages/core"), os.environ.get("PYTHONPATH", "")]
        ).rstrip(os.pathsep),
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        TOKENIZERS_PARALLELISM="false",
    )
    started_at = datetime.now(timezone.utc).isoformat()
    started = time.monotonic()
    record = {
        "started_at": started_at,
        "wall_limit_seconds": WALL_LIMIT_SECONDS,
        "rss_limit_bytes": RSS_LIMIT_BYTES,
        "sample_interval_seconds": SAMPLE_INTERVAL_SECONDS,
        "minimum_disk_free_bytes": MIN_FREE_BYTES,
        "preflight_disk_free_bytes": required_free,
        "disk_free_before": shutil.disk_usage(ROOT).free,
        "system": platform.system(),
        "machine": platform.machine(),
        "mode": "bge_m3_int8" if args.bge_m3_int8 else "mock" if args.mock else "local_model",
        "candidate_dataset": args.candidate_dataset or ("v3" if not args.bge_m3_int8 else None),
    }
    child = None
    reason = "completed"
    sampled_peak = 0
    output_identity = None
    with tempfile.TemporaryFile() as log:
        try:
            child = subprocess.Popen(
                command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT
            )
            while child.poll() is None:
                try:
                    sampled_peak = max(sampled_peak, sample_rss(child.pid))
                except (OSError, ValueError, subprocess.SubprocessError):
                    if child.poll() is None:
                        reason = "monitor_failed"
                    break
                if sampled_peak > RSS_LIMIT_BYTES:
                    reason = "rss_limit_exceeded"
                    break
                if shutil.disk_usage(ROOT).free < MIN_FREE_BYTES:
                    reason = "disk_reserve_breached"
                    break
                if time.monotonic() - started > WALL_LIMIT_SECONDS:
                    reason = "wall_limit_exceeded"
                    break
                try:
                    info = outputs[0].lstat()
                    output_identity = (info.st_dev, info.st_ino)
                except FileNotFoundError:
                    pass
                time.sleep(SAMPLE_INTERVAL_SECONDS)
        except OSError:
            reason = "launch_failed"
        finally:
            if child is not None and child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=5)
        log.seek(0, os.SEEK_END)
        end = log.tell()
        log.seek(max(0, end - 4000))
        detail = log.read().decode("utf-8", errors="replace")[-1500:]

    exit_code = child.returncode if child is not None else None
    try:
        info = outputs[0].lstat()
        final_identity = (info.st_dev, info.st_ino)
        if output_identity is None:
            output_identity = final_identity
    except FileNotFoundError:
        final_identity = None
    result_digest = sha256_file(outputs[0]) if final_identity is not None else None
    elapsed = time.monotonic() - started
    if reason == "completed" and exit_code != 0:
        reason = "child_failed"
    if reason == "completed" and elapsed > WALL_LIMIT_SECONDS:
        reason = "wall_limit_exceeded"
    if reason == "completed" and exit_code == 0:
        measured_peak = result_peak_rss(outputs[0])
        if measured_peak is None:
            reason = "missing_or_invalid_rss_receipt"
        else:
            if measured_peak > RSS_LIMIT_BYTES:
                reason = "rss_limit_exceeded"
    disk_free_after = shutil.disk_usage(ROOT).free
    if reason == "completed" and disk_free_after < MIN_FREE_BYTES:
        reason = "disk_reserve_breached"
    record.update(
        {
            "reason": reason,
            "exit_code": exit_code,
            "wall_seconds": elapsed,
            "sampled_peak_rss_bytes": sampled_peak,
            "result_sha256": result_digest,
            "child_detail_tail": detail,
            "output_complete": bool(exit_code == 0 and reason == "completed" and result_digest),
            "disk_free_after": disk_free_after,
        }
    )
    with outputs[1].open("x", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
        handle.write("\n")
    print(json.dumps(record, indent=2))
    return 0 if record["output_complete"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

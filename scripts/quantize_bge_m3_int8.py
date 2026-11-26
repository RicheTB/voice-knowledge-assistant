"""Create a bounded, local-only INT8 BGE-M3 ONNX candidate from pinned FP32 assets."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from vka_core.model_assets import AssetFile, AssetManifest, verify_assets
from vka_core.retrieval_eval import read_json

REVISION = "5617a9f61b028005a4858fdac845db406aefb181"
FP32_MANIFEST_SHA256 = "f4579bbdb7975ed00c129827e5c7377d5678b1b088a50c79b14453cb2219de0b"
MAX_ASSET_BYTES = 2 * 1024**3
MAX_TOTAL_ASSET_BYTES = 2 * 1024**3
MIN_FREE_BYTES = 5 * 1024**3
MAX_SECONDS = 1200
MAX_RSS_BYTES = 4 * 1024**3
PRE_QUANTIZATION_FREE_BYTES = MIN_FREE_BYTES + MAX_RSS_BYTES
MONITOR_INTERVAL_SECONDS = 0.1


def digest_file(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as source:
        while chunk := source.read(1024**2):
            size += len(chunk)
            if size > MAX_ASSET_BYTES:
                raise ValueError("candidate asset exceeds byte limit")
            digest.update(chunk)
    if size < 1:
        raise ValueError("empty candidate asset")
    return size, digest.hexdigest()


def process_rss(pid: int) -> int:
    sample = subprocess.run(
        ["/bin/ps", "-o", "rss=", "-p", str(pid)],
        capture_output=True,
        text=True,
        timeout=2,
        check=False,
    )
    if sample.returncode != 0 or not sample.stdout.strip():
        raise ValueError("quantization process monitor failed")
    return int(sample.stdout.strip()) * 1024


def validate_candidate_asset_total(files: list[AssetFile]) -> int:
    total = sum(item.size for item in files)
    if total > MAX_TOTAL_ASSET_BYTES:
        raise ValueError("candidate assets exceed total byte limit")
    return total


def run_quantizer(source: Path, output: Path) -> dict:
    code = (
        "from onnxruntime.quantization import QuantType, quantize_dynamic; "
        "import sys; quantize_dynamic(sys.argv[1], sys.argv[2], "
        "weight_type=QuantType.QInt8, per_channel=True, reduce_range=False)"
    )
    command = [sys.executable, "-c", code, str(source), str(output)]
    disk_free_before = shutil.disk_usage(output.parent).free
    log = tempfile.TemporaryFile()
    child = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
    started = time.monotonic()
    peak = 0
    reason = "completed"
    try:
        while child.poll() is None:
            if shutil.disk_usage(output.parent).free < MIN_FREE_BYTES:
                reason = "disk_reserve_breached"
                break
            try:
                peak = max(peak, process_rss(child.pid))
            except (OSError, ValueError, subprocess.SubprocessError):
                if child.poll() is None:
                    reason = "monitor_failed"
                break
            if peak > MAX_RSS_BYTES:
                reason = "rss_limit_exceeded"
                break
            if time.monotonic() - started > MAX_SECONDS:
                reason = "wall_limit_exceeded"
                break
            time.sleep(MONITOR_INTERVAL_SECONDS)
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
    if child.returncode != 0 or reason != "completed":
        log.seek(0, os.SEEK_END)
        end = log.tell()
        log.seek(max(0, end - 4000))
        detail = log.read().decode("utf-8", errors="replace")[-1500:]
        log.close()
        raise ValueError(
            f"quantization failed ({reason}, exit={child.returncode}): {detail}"
        )
    log.close()
    disk_free_after = shutil.disk_usage(output.parent).free
    if disk_free_after < MIN_FREE_BYTES:
        raise ValueError("quantization completed below disk reserve")
    return {
        "wall_seconds": time.monotonic() - started,
        "sampled_peak_rss_bytes": peak,
        "minimum_disk_free_bytes": MIN_FREE_BYTES,
        "disk_free_before": disk_free_before,
        "disk_free_after": disk_free_after,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", required=True, type=Path)
    parser.add_argument("--source-assets", required=True, type=Path)
    parser.add_argument("--output-root", required=True, type=Path)
    parser.add_argument("--manifest-output", required=True, type=Path)
    args = parser.parse_args(argv)
    source_root = args.source_root.absolute()
    output_root = args.output_root.absolute()
    manifest_output = args.manifest_output.absolute()
    candidate_created = False
    manifest_created = False
    try:
        value, raw = read_json(args.source_assets)
        if hashlib.sha256(raw).hexdigest() != FP32_MANIFEST_SHA256:
            raise ValueError("unexpected pinned FP32 manifest")
        source_manifest = AssetManifest.model_validate(value)
        if source_manifest.repo_id != "BAAI/bge-m3" or source_manifest.revision != REVISION:
            raise ValueError("unexpected source model identity")
        outputs_exist = (
            output_root.exists()
            or output_root.is_symlink()
            or manifest_output.exists()
            or manifest_output.is_symlink()
        )
        if outputs_exist:
            raise ValueError("candidate outputs must not exist")
        for output_path in (output_root, manifest_output):
            if (
                output_path == source_root
                or output_path in source_root.parents
                or source_root in output_path.parents
            ):
                raise ValueError("candidate outputs must be separate from source assets")
        if output_root == manifest_output or output_root in manifest_output.parents:
            raise ValueError("candidate manifest must be outside the candidate root")
        if shutil.disk_usage(output_root.parent).free < PRE_QUANTIZATION_FREE_BYTES:
            raise ValueError("insufficient disk reserve for quantization headroom")
        external_data = source_root / "onnx/model.onnx_data"
        if external_data.stat().st_nlink > 1:
            raise ValueError(
                "source external data has hard links; stage an independent copy-on-write clone"
            )
        verify_assets(source_root, source_manifest)
        output_root.mkdir(parents=True, exist_ok=False)
        candidate_created = True
        output_onnx = output_root / "onnx"
        output_onnx.mkdir()
        for name in (
            "config.json",
            "tokenizer.json",
            "tokenizer_config.json",
            "special_tokens_map.json",
            "Constant_7_attr__value",
        ):
            shutil.copyfile(source_root / "onnx" / name, output_onnx / name)
        quantization = run_quantizer(
            source_root / "onnx/model.onnx", output_onnx / "model.onnx"
        )
        asset_files = []
        for path in sorted(output_onnx.iterdir()):
            if path.is_symlink() or not path.is_file():
                raise ValueError("unexpected candidate asset type")
            size, sha256 = digest_file(path)
            asset_files.append(
                AssetFile(path=f"onnx/{path.name}", size=size, sha256=sha256)
            )
        candidate_bytes = validate_candidate_asset_total(asset_files)
        candidate_manifest = AssetManifest(
            repo_id="BAAI/bge-m3",
            revision=REVISION,
            files=asset_files,
        )
        manifest_bytes = json.dumps(
            candidate_manifest.model_dump(), ensure_ascii=False, indent=2
        ).encode("utf-8") + b"\n"
        manifest_output.parent.mkdir(parents=True, exist_ok=True)
        with manifest_output.open("xb") as handle:
            manifest_created = True
            handle.write(manifest_bytes)
        verified = verify_assets(output_root, candidate_manifest)
        original_bytes = sum(item.size for item in source_manifest.files)
        if verified["total_bytes"] != candidate_bytes:
            raise ValueError("candidate asset size changed during verification")
        print(
            json.dumps(
                {
                    "source_revision": REVISION,
                    "source_manifest_sha256": FP32_MANIFEST_SHA256,
                    "candidate_manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
                    "candidate_manifest_path": str(manifest_output),
                    "candidate_root": str(output_root),
                    "quantization": "ONNX Runtime dynamic per-channel QInt8",
                    "original_asset_bytes": original_bytes,
                    "candidate_asset_bytes": candidate_bytes,
                    "size_ratio": candidate_bytes / original_bytes,
                    "verification": verified,
                    **quantization,
                },
                indent=2,
            )
        )
    except Exception as exc:
        if manifest_created:
            manifest_output.unlink(missing_ok=True)
        if candidate_created:
            shutil.rmtree(output_root, ignore_errors=True)
        print(
            f"BGE-M3 INT8 candidate generation failed: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

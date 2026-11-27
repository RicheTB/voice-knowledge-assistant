"""Download and verify only the pinned public DEV-063 model files."""

import argparse
import concurrent.futures
import fcntl
import hashlib
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

from vka_core.retrieval_eval import read_json

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "evals/dev063-model-candidates-v1/model-assets.json"
MANIFEST_SHA256 = "d09545b410dad4d3036808db1e05405b9ed7a7f6797a8cf00e7e0a7617ce6cb9"
MIN_FREE_BYTES = 5 * 1024**3
MAX_TOTAL_BYTES = 2 * 1024**3
MAX_WALL_SECONDS = 900
MAX_RSS_BYTES = 2 * 1024**3
SAMPLE_INTERVAL_SECONDS = 0.25
RANGE_CHUNK_BYTES = 1024**2
RANGE_WORKERS = 32
RANGE_REQUEST_TIMEOUT_SECONDS = 60


def hashes(path: Path) -> tuple[str, str]:
    sha256 = hashlib.sha256()
    git_blob = hashlib.sha1()
    size = path.stat().st_size
    git_blob.update(f"blob {size}\0".encode("ascii"))
    with path.open("rb") as handle:
        while chunk := handle.read(1024**2):
            sha256.update(chunk)
            git_blob.update(chunk)
    return sha256.hexdigest(), git_blob.hexdigest()


def verify_snapshot(snapshot: Path, model: dict) -> dict:
    verified = []
    for item in model["files"]:
        path = snapshot / item["path"]
        if path.is_symlink() and not path.exists():
            raise ValueError("snapshot contains a broken model asset link")
        if not path.is_file() or path.stat().st_size != item["size"]:
            raise ValueError("model asset size mismatch")
        sha256, git_blob = hashes(path)
        if item.get("sha256") and sha256 != item["sha256"]:
            raise ValueError("model asset SHA-256 mismatch")
        if item.get("git_blob_sha1") and git_blob != item["git_blob_sha1"]:
            raise ValueError("model asset Git blob hash mismatch")
        verified.append({"path": item["path"], "size": item["size"], "sha256": sha256})
    return {
        "repo_id": model["repo_id"],
        "revision": model["revision"],
        "files": verified,
        "total_bytes": sum(item["size"] for item in model["files"]),
    }


def _pinned_models() -> tuple[dict, int]:
    manifest, raw = read_json(MANIFEST)
    if hashlib.sha256(raw).hexdigest() != MANIFEST_SHA256:
        raise ValueError("pinned model asset manifest changed")
    models = manifest["models"]
    total_bytes = sum(item["size"] for model in models.values() for item in model["files"])
    if total_bytes > MAX_TOTAL_BYTES:
        raise ValueError("pinned downloads exceed byte limit")
    return models, total_bytes


def _fetch_range(url: str, start: int, end: int, total: int) -> bytes:
    for attempt in range(3):
        request = Request(
            url,
            headers={"Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"},
        )
        try:
            with urlopen(request, timeout=RANGE_REQUEST_TIMEOUT_SECONDS) as response:
                expected_range = f"bytes {start}-{end}/{total}"
                if (
                    response.status != 206
                    or response.headers.get("Content-Range") != expected_range
                ):
                    raise ValueError("model server returned an unexpected byte range")
                payload = response.read(end - start + 2)
            if len(payload) != end - start + 1:
                raise ValueError("model server returned an incomplete byte range")
            return payload
        except (http.client.HTTPException, OSError, TimeoutError, URLError):
            if attempt == 2:
                raise
            time.sleep(0.5 * (attempt + 1))
    raise AssertionError("unreachable range retry state")


def _weight_owner_content(model: dict, item: dict) -> bytes:
    return json.dumps(
        {
            "manifest_sha256": MANIFEST_SHA256,
            "repo_id": model["repo_id"],
            "revision": model["revision"],
            "path": item["path"],
        },
        sort_keys=True,
    ).encode("utf-8")


def _write_all(fd: int, payload: bytes) -> None:
    offset = 0
    while offset < len(payload):
        written = os.write(fd, payload[offset:])
        if written <= 0:
            raise OSError("short write while persisting model download ownership")
        offset += written


def _remove_orphaned_owner_temps(owner: Path, payload: bytes) -> None:
    digest = hashlib.sha256(payload).hexdigest()
    pattern = f".{owner.name}.{digest}.*.tmp"
    for temp in owner.parent.glob(pattern):
        if temp.is_symlink() or not temp.is_file():
            raise ValueError("temporary weight ownership marker is not a regular file")
        temp.unlink()


def _publish_weight_owner(owner: Path, payload: bytes) -> None:
    digest = hashlib.sha256(payload).hexdigest()
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{owner.name}.{digest}.", suffix=".tmp", dir=owner.parent
    )
    temp = Path(temp_name)
    try:
        try:
            _write_all(fd, payload)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.link(temp, owner)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    else:
        temp.unlink(missing_ok=True)


def _download_weight_ranges(snapshot: Path, model: dict, item: dict) -> None:
    path = snapshot / item["path"]
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        if not path.exists():
            raise ValueError("weight destination is a broken symlink")
        existing_weight = path.resolve(strict=True)
    else:
        existing_weight = path
    if existing_weight.exists():
        if not existing_weight.is_file() or existing_weight.stat().st_size != item["size"]:
            raise ValueError("pre-existing weight does not match the pinned size")
        sha256, git_blob = hashes(existing_weight)
        if item.get("sha256") and sha256 != item["sha256"]:
            raise ValueError("pre-existing weight does not match the pinned SHA-256")
        if item.get("git_blob_sha1") and git_blob != item["git_blob_sha1"]:
            raise ValueError("pre-existing weight does not match the pinned Git blob hash")
        return

    partial = path.with_name(f"{path.name}.dev063-incomplete")
    owner = partial.with_name(f"{partial.name}.owner")
    lock_path = partial.with_name(f"{partial.name}.lock")
    owner_content = _weight_owner_content(model, item)
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("another download owns this pinned weight") from error
        if partial.is_symlink() or owner.is_symlink():
            raise ValueError("incomplete weight metadata is a pre-existing symlink")
        if partial.exists() or owner.exists():
            if not owner.is_file() or owner.read_bytes() != owner_content:
                raise ValueError("incomplete weight is not owned by this pinned download")
            partial.unlink(missing_ok=True)
            owner.unlink()
        _remove_orphaned_owner_temps(owner, owner_content)
        _publish_weight_owner(owner, owner_content)
        _download_weight_ranges_locked(model, item, path, partial, owner)
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)


def _download_weight_ranges_locked(
    model: dict,
    item: dict,
    path: Path,
    partial: Path,
    owner: Path,
) -> None:
    url = f"https://huggingface.co/{model['repo_id']}/resolve/{model['revision']}/{item['path']}"
    total = item["size"]
    fd = os.open(partial, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
    try:
        os.ftruncate(fd, total)
        ranges = [
            (start, min(start + RANGE_CHUNK_BYTES, total) - 1)
            for start in range(0, total, RANGE_CHUNK_BYTES)
        ]

        def write_range(byte_range: tuple[int, int]) -> None:
            start, end = byte_range
            payload = _fetch_range(url, start, end, total)
            offset = 0
            while offset < len(payload):
                written = os.pwrite(fd, payload[offset:], start + offset)
                if written <= 0:
                    raise OSError("short write while assembling model weight")
                offset += written

        with concurrent.futures.ThreadPoolExecutor(max_workers=RANGE_WORKERS) as pool:
            futures = [pool.submit(write_range, byte_range) for byte_range in ranges]
            for future in concurrent.futures.as_completed(futures):
                future.result()
        os.fsync(fd)
    except BaseException:
        os.close(fd)
        partial.unlink(missing_ok=True)
        owner.unlink(missing_ok=True)
        raise
    else:
        os.close(fd)

    sha256, git_blob = hashes(partial)
    if partial.stat().st_size != total:
        partial.unlink(missing_ok=True)
        owner.unlink(missing_ok=True)
        raise ValueError("downloaded weight size mismatch")
    if item.get("sha256") and sha256 != item["sha256"]:
        partial.unlink(missing_ok=True)
        owner.unlink(missing_ok=True)
        raise ValueError("downloaded weight SHA-256 mismatch")
    if item.get("git_blob_sha1") and git_blob != item["git_blob_sha1"]:
        partial.unlink(missing_ok=True)
        owner.unlink(missing_ok=True)
        raise ValueError("downloaded weight Git blob hash mismatch")
    partial.replace(path)
    owner.unlink()


def _download(cache: Path) -> dict:
    models, total_bytes = _pinned_models()
    cache.mkdir(parents=True, exist_ok=True)
    if cache.is_symlink() or not cache.is_dir():
        raise ValueError("cache path must be a real directory")
    if shutil.disk_usage(cache).free < MIN_FREE_BYTES + total_bytes:
        raise ValueError("insufficient disk reserve for pinned model files")
    os.environ["HF_HUB_DISABLE_XET"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    from huggingface_hub import snapshot_download

    output = []
    for model in models.values():
        weight_items = [
            item
            for item in model["files"]
            if item["path"].endswith(("model.safetensors", "model.onnx"))
        ]
        if len(weight_items) != 1:
            raise ValueError("pinned model must contain exactly one supported weight file")
        small_files = [item for item in model["files"] if item not in weight_items]
        snapshot = Path(
            snapshot_download(
                repo_id=model["repo_id"],
                revision=model["revision"],
                cache_dir=cache,
                allow_patterns=[item["path"] for item in small_files],
                local_files_only=False,
                token=False,
                max_workers=1,
                etag_timeout=15,
            )
        )
        if snapshot.name != model["revision"]:
            raise ValueError("downloaded snapshot revision mismatch")
        _download_weight_ranges(snapshot, model, weight_items[0])
        output.append(verify_snapshot(snapshot, model))
        if shutil.disk_usage(cache).free < MIN_FREE_BYTES:
            raise ValueError("minimum disk reserve reached during model download")
    return {"verified_models": output, "pinned_asset_bytes": total_bytes}


def _sample_rss(pid: int) -> int:
    result = subprocess.run(
        ["/bin/ps", "-o", "rss=", "-p", str(pid)],
        capture_output=True,
        text=True,
        timeout=2,
        check=False,
    )
    if result.returncode != 0 or not result.stdout.strip():
        raise ValueError("download process monitor failed")
    return int(result.stdout.strip()) * 1024


def _terminate(child: subprocess.Popen) -> None:
    if child.poll() is not None:
        return
    child.terminate()
    try:
        child.wait(timeout=5)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=5)


def worker_result_from_log(detail: str) -> dict:
    decoder = json.JSONDecoder()
    for index in range(len(detail) - 1, -1, -1):
        if detail[index] != "{":
            continue
        try:
            result, _ = decoder.raw_decode(detail[index:])
        except json.JSONDecodeError:
            continue
        if (
            isinstance(result, dict)
            and isinstance(result.get("verified_models"), list)
            and type(result.get("pinned_asset_bytes")) is int
        ):
            return result
    raise ValueError("worker log has no valid model download receipt")


def _supervise(cache: Path) -> int:
    cache = cache.absolute()
    if cache.is_symlink():
        print("DEV-063 model download failed (unsafe cache path)", file=sys.stderr)
        return 2
    if not cache.parent.is_dir() or cache.parent.is_symlink():
        print("DEV-063 model download failed (invalid cache parent)", file=sys.stderr)
        return 2
    disk_path = cache if cache.exists() else cache.parent
    try:
        _, total_bytes = _pinned_models()
    except (OSError, KeyError, TypeError, ValueError):
        print("DEV-063 model download failed (invalid pinned manifest)", file=sys.stderr)
        return 2
    required_free = MIN_FREE_BYTES + total_bytes
    if shutil.disk_usage(disk_path).free < required_free:
        print(
            "DEV-063 model download failed (insufficient download reserve)",
            file=sys.stderr,
        )
        return 2
    env = dict(os.environ)
    for key in ("HF_TOKEN", "HUGGINGFACEHUB_API_TOKEN", "HF_API_TOKEN"):
        env.pop(key, None)
    env["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    command = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--cache-dir",
        str(cache),
        "--_worker",
    ]
    started = time.monotonic()
    peak = 0
    reason = "completed"
    with tempfile.TemporaryFile() as log:
        try:
            child = subprocess.Popen(
                command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT
            )
            while child.poll() is None:
                free = shutil.disk_usage(disk_path).free
                if free < MIN_FREE_BYTES:
                    reason = "disk_reserve_breached"
                    break
                peak = max(peak, _sample_rss(child.pid))
                if peak > MAX_RSS_BYTES:
                    reason = "rss_limit_exceeded"
                    break
                if time.monotonic() - started > MAX_WALL_SECONDS:
                    reason = "wall_limit_exceeded"
                    break
                time.sleep(SAMPLE_INTERVAL_SECONDS)
        except (OSError, ValueError, subprocess.SubprocessError):
            reason = "monitor_or_launch_failed"
        finally:
            if "child" in locals():
                _terminate(child)
        exit_code = child.returncode if "child" in locals() else None
        log.seek(0, os.SEEK_END)
        end = log.tell()
        log.seek(0 if exit_code == 0 else max(0, end - 4000))
        detail = log.read(64 * 1024).decode("utf-8", errors="replace")
    if reason == "completed" and time.monotonic() - started > MAX_WALL_SECONDS:
        reason = "wall_limit_exceeded"
    if reason == "completed" and exit_code != 0:
        reason = "worker_failed"
    disk_free_after = shutil.disk_usage(disk_path).free
    if reason == "completed" and disk_free_after < MIN_FREE_BYTES:
        reason = "disk_reserve_breached"
    receipt = {
        "reason": reason,
        "exit_code": exit_code,
        "wall_seconds": time.monotonic() - started,
        "sampled_peak_rss_bytes": peak,
        "minimum_disk_free_bytes": MIN_FREE_BYTES,
        "preflight_disk_free_bytes": required_free,
        "disk_free_after": disk_free_after,
    }
    if reason == "completed":
        try:
            receipt["worker_result"] = worker_result_from_log(detail)
        except ValueError:
            reason = "invalid_worker_receipt"
            receipt["reason"] = reason
    print(json.dumps(receipt, indent=2))
    if reason != "completed":
        print(f"DEV-063 model download stopped ({reason})", file=sys.stderr)
        return 2
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-dir", required=True, type=Path)
    parser.add_argument("--_worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args._worker:
        try:
            print(json.dumps(_download(args.cache_dir.absolute()), indent=2))
            return 0
        except Exception as error:
            print(
                f"DEV-063 model download failed ({type(error).__name__})",
                file=sys.stderr,
            )
            return 2
    return _supervise(args.cache_dir)


if __name__ == "__main__":
    raise SystemExit(main())

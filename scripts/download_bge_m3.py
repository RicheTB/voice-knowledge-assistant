"""Explicit download of the pinned public BGE-M3 ONNX snapshot; no CLI overrides.

Only the repository's download.json supplies official sizes and digests. Re-runs
verify complete files; existing partials and inconsistent receipts require manual
inspection. Reads use HTTPResponse.read1 without accumulating a full body chunk.
A scoped POSIX alarm also bounds each complete HTTPS open/read call to
<=30s and the remaining deadline, including dribbling headers/chunk framing.
This command runs on the main thread and refuses an existing interval timer.
Local OS operations are checked on return and cannot produce PASS after the
deadline. Hashing is streaming and budgeted too.
"""

import hashlib
import http.client
import json
import os
import shutil
import signal
import stat
import sys
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "evals/bge-m3-cpu-v1/download.json"
DEST = ROOT / "models/bge-m3-5617a9f"
REPO = "BAAI/bge-m3"
REVISION = "5617a9f61b028005a4858fdac845db406aefb181"
FILES = frozenset(
    f"onnx/{name}"
    for name in (
        "Constant_7_attr__value",
        "config.json",
        "model.onnx",
        "tokenizer.json",
        "tokenizer_config.json",
        "special_tokens_map.json",
        "model.onnx_data",
    )
)
MIN_FREE = 8 * 1024**3
MAX_BYTES = 3 * 1024**3
MAX_SECONDS = 1200
CHUNK = 1024**2


class DownloadError(ValueError):
    """A bounded diagnostic, without local paths or server-controlled content."""


class Budget:
    def __init__(self):
        self.started = time.monotonic()
        self.deadline = self.started + MAX_SECONDS

    def check(self, additional=0):
        if time.monotonic() >= self.deadline:
            raise DownloadError("download deadline exceeded")
        if shutil.disk_usage(ROOT).free - additional < MIN_FREE:
            raise DownloadError("insufficient disk reserve")
        if time.monotonic() >= self.deadline:
            raise DownloadError("download deadline exceeded")

    def timeout(self):
        self.check()
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise DownloadError("download deadline exceeded")
        return min(30.0, remaining)


@contextmanager
def _network_wait(budget):
    """Socket inactivity timeouts alone do not bound dribbling HTTP framing."""
    timeout = budget.timeout()
    if threading.current_thread() is not threading.main_thread():
        raise DownloadError("HTTPS timeout guard requires the main thread")
    if signal.getitimer(signal.ITIMER_REAL) != (0.0, 0.0):
        raise DownloadError("HTTPS timeout guard requires an unused interval timer")

    def expired(signum, frame):
        raise DownloadError("HTTPS operation timed out")

    previous = signal.signal(signal.SIGALRM, expired)
    try:
        signal.setitimer(signal.ITIMER_REAL, timeout)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
    budget.check()


def _identity(info):
    return info.st_dev, info.st_ino


def _version(info):
    return (
        *_identity(info),
        info.st_mode,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


@contextmanager
def _parent(path, budget, *, create=False):
    """Walk absolute parents by descriptor; never follow even ancestor symlinks."""
    if not path.is_absolute() or ".." in path.parts:
        raise DownloadError("invalid local asset path")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK
    budget.check()
    descriptor = os.open(path.anchor, flags)
    try:
        for name in path.parts[1:-1]:
            budget.check()
            try:
                child = os.open(name, flags, dir_fd=descriptor)
            except FileNotFoundError:
                if not create:
                    raise
                os.mkdir(name, dir_fd=descriptor)
                budget.check()
                child = os.open(name, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        budget.check()
        yield descriptor
    finally:
        os.close(descriptor)


def _state(path, budget):
    try:
        with _parent(path, budget) as parent:
            info = os.lstat(path.name, dir_fd=parent)
            budget.check()
            return info
    except FileNotFoundError:
        budget.check()
        return None


def _regular(info):
    if not stat.S_ISREG(info.st_mode):
        raise DownloadError("asset or receipt is not a regular file (symlinks forbidden)")


@contextmanager
def _source(path, budget):
    with _parent(path, budget) as parent:
        before = os.lstat(path.name, dir_fd=parent)
        _regular(before)
        budget.check()
        descriptor = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        try:
            opened = os.fstat(descriptor)
            _regular(opened)
            if _version(before) != _version(opened):
                raise DownloadError("file changed before verification")
            budget.check()
            yield descriptor, opened
            budget.check()
            if _version(opened) != _version(os.fstat(descriptor)) or _version(opened) != _version(
                os.lstat(path.name, dir_fd=parent)
            ):
                raise DownloadError("file changed during verification")
            budget.check()
        finally:
            os.close(descriptor)


def _hash(path, size, budget):
    sha256, blob = hashlib.sha256(), hashlib.sha1()
    blob.update(f"blob {size}\0".encode())
    with _source(path, budget) as (source, info):
        if info.st_size != size:
            raise DownloadError("asset size mismatch")
        count = 0
        while count < size:
            budget.check()
            chunk = os.read(source, min(CHUNK, size - count))
            budget.check()
            if not chunk:
                raise DownloadError("incomplete asset")
            count += len(chunk)
            sha256.update(chunk)
            blob.update(chunk)
            budget.check()
    budget.check()
    return (sha256.hexdigest(), blob.hexdigest()), info


def digests(path: Path, size: int, *, budget=None) -> tuple[str, str]:
    return _hash(path, size, budget if budget is not None else Budget())[0]


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise DownloadError("invalid download specification")
        result[key] = value
    return result


def _specification(budget):
    with _source(SPEC, budget) as (source, info):
        if info.st_size > 64 * 1024:
            raise DownloadError("invalid download specification")
        raw = bytearray()
        while len(raw) < info.st_size:
            budget.check()
            chunk = os.read(source, info.st_size - len(raw))
            budget.check()
            if not chunk:
                raise DownloadError("invalid download specification")
            raw.extend(chunk)
    try:
        spec = json.loads(raw, object_pairs_hook=_unique_object)
    except (ValueError, UnicodeError):
        raise DownloadError("invalid download specification") from None
    if (
        not isinstance(spec, dict)
        or set(spec) != {"repo_id", "revision", "files"}
        or spec["repo_id"] != REPO
        or spec["revision"] != REVISION
        or not isinstance(spec["files"], list)
        or len(spec["files"]) != len(FILES)
    ):
        raise DownloadError("unexpected download specification")
    seen = set()
    total = 0
    for item in spec["files"]:
        budget.check()
        if not isinstance(item, dict) or set(item) != {"path", "size", "algorithm", "digest"}:
            raise DownloadError("invalid asset specification")
        name, size, algorithm, digest = (
            item["path"],
            item["size"],
            item["algorithm"],
            item["digest"],
        )
        if not isinstance(name, str) or name not in FILES or name in seen:
            raise DownloadError("unexpected or duplicate download path")
        if type(size) is not int or not 0 < size <= MAX_BYTES:
            raise DownloadError("invalid asset size")
        length = (
            {"sha256": 64, "git-blob-sha1": 40}.get(algorithm) if isinstance(algorithm, str) else 0
        )
        if (
            not length
            or not isinstance(digest, str)
            or len(digest) != length
            or any(char not in "0123456789abcdef" for char in digest)
        ):
            raise DownloadError("invalid official digest")
        seen.add(name)
        total += size
    if total > MAX_BYTES:
        raise DownloadError("download exceeds budget")
    budget.check()
    return spec


def _official(actual, item):
    index = 0 if item["algorithm"] == "sha256" else 1
    if actual[index] != item["digest"]:
        raise DownloadError("asset failed official digest")


def _cleanup(parent, name, owned):
    """Remove only this invocation's inode, never a replaced/pre-existing file."""
    try:
        if _identity(os.lstat(name, dir_fd=parent)) == _identity(owned):
            os.unlink(name, dir_fd=parent)
    except FileNotFoundError:
        pass


def _download(target, item, budget):
    with _parent(target, budget, create=True) as parent:
        partial = target.name + ".part"
        budget.check()
        try:
            output = os.open(
                partial,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_NONBLOCK,
                0o600,
                dir_fd=parent,
            )
        except FileExistsError:
            raise DownloadError(
                "existing .part requires manual inspection; nothing removed"
            ) from None
        owned = os.fstat(output)
        try:
            # fdopen owns the descriptor, including on response/read/write failures.
            with os.fdopen(output, "wb", buffering=0) as sink:
                budget.check()
                url = f"https://huggingface.co/{REPO}/resolve/{REVISION}/{item['path']}"
                timeout = budget.timeout()
                response = None
                try:
                    with _network_wait(budget):
                        response = urllib.request.urlopen(url, timeout=timeout)
                except BaseException:
                    if response is not None:
                        response.close()
                    raise
                with response:
                    budget.check()
                    if response.status != 200 or not response.url.startswith("https://"):
                        raise DownloadError("invalid download response")
                    count, next_report = 0, 128 * 1024**2
                    while True:
                        budget.check()
                        if response.fp is None:
                            break  # HTTPResponse closes fp at Content-Length / EOF.
                        # urllib's HTTPResponse exposes the underlying socket here.
                        # Fail closed if this isn't the expected HTTPS response type.
                        response.fp.raw._sock.settimeout(budget.timeout())
                        with _network_wait(budget):
                            chunk = response.read1(min(CHUNK, item["size"] - count + 1))
                        budget.check()
                        if not chunk:
                            break
                        count += len(chunk)
                        if count > item["size"]:
                            raise DownloadError("asset exceeds expected size")
                        budget.check(len(chunk))
                        if sink.write(chunk) != len(chunk):
                            raise DownloadError("incomplete asset write")
                        budget.check()
                        if count >= next_report:
                            print(f"downloaded {item['path']}: {count // CHUNK} MiB", flush=True)
                            next_report += 128 * CHUNK
                    if count != item["size"]:
                        raise DownloadError("incomplete download response")
                budget.check()
            actual, checked = _hash(target.with_name(partial), item["size"], budget)
            _official(actual, item)
            budget.check()
            if _identity(checked) != _identity(owned) or _version(checked) != _version(
                os.lstat(partial, dir_fd=parent)
            ):
                raise DownloadError("partial changed before publication")
            budget.check()
            # Hard-link publication is atomic and refuses to replace an existing target.
            os.link(
                partial, target.name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False
            )
            budget.check()
        finally:
            _cleanup(parent, partial, owned)


def _receipt(path, payload, budget):
    with _parent(path, budget, create=True) as parent:
        budget.check()
        try:
            output = os.open(
                path.name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_NONBLOCK,
                0o600,
                dir_fd=parent,
            )
        except FileExistsError:
            # An existing receipt is immutable: verify exact canonical bytes instead.
            with _source(path, budget) as (source, info):
                if info.st_size != len(payload):
                    raise DownloadError("existing receipt differs; nothing overwritten")
                actual = bytearray()
                while len(actual) < len(payload):
                    budget.check()
                    chunk = os.read(source, len(payload) - len(actual))
                    budget.check()
                    if not chunk:
                        raise DownloadError("incomplete existing receipt; nothing overwritten")
                    actual.extend(chunk)
                if actual != payload:
                    raise DownloadError("existing receipt differs; nothing overwritten")
            return
        owned = os.fstat(output)
        try:
            with os.fdopen(output, "wb", buffering=0) as sink:
                budget.check(len(payload))
                if sink.write(payload) != len(payload):
                    raise DownloadError("incomplete receipt write")
                budget.check()
            budget.check()
        except BaseException:
            _cleanup(parent, path.name, owned)
            raise


def main() -> None:
    budget = Budget()
    spec = _specification(budget)
    receipt = DEST / "verified-manifest.json"
    previous = _state(receipt, budget)
    if previous is not None:
        _regular(previous)
    missing = 0
    for item in spec["files"]:
        target = DEST / item["path"]
        if _state(target.with_name(target.name + ".part"), budget) is not None:
            raise DownloadError("existing .part requires manual inspection; nothing removed")
        info = _state(target, budget)
        if info is None:
            missing += item["size"]
        else:
            _regular(info)
            if info.st_size != item["size"]:
                raise DownloadError("existing asset size mismatch")
    budget.check(missing)
    manifest = {"repo_id": REPO, "revision": REVISION, "files": []}
    verified = []
    for item in spec["files"]:
        budget.check()
        target = DEST / item["path"]
        if _state(target, budget) is None:
            _download(target, item, budget)
        actual, info = _hash(target, item["size"], budget)
        _official(actual, item)
        verified.append((target, _version(info)))
        manifest["files"].append({"path": item["path"], "size": item["size"], "sha256": actual[0]})
        budget.check()
        print(f"verified {item['path']} ({item['size']} bytes)", flush=True)
    for target, version in verified:
        info = _state(target, budget)
        if info is None or _version(info) != version:
            raise DownloadError("asset changed after verification")
    budget.check()
    _receipt(receipt, (json.dumps(manifest, indent=2) + "\n").encode(), budget)
    budget.check()
    elapsed = time.monotonic() - budget.started
    budget.check()
    print(f"PASS: public snapshot verified in {elapsed:.1f}s", flush=True)


def _run():
    try:
        main()
    except DownloadError as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1
    except (OSError, urllib.error.URLError, http.client.HTTPException, AttributeError, TypeError):
        print("FAIL: local I/O or HTTPS operation failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(_run())

"""Offline downloader regressions: every asset, receipt and response is temporary."""

import hashlib
import http.client
import importlib.util
import io
import json
import os
import socket
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/download_bge_m3.py"
loader = importlib.util.spec_from_file_location("bge_download_under_test", SCRIPT)
download = importlib.util.module_from_spec(loader)
loader.loader.exec_module(download)


class Response:
    status = 200
    url = "https://official-cdn.example/asset"

    def __init__(self, body):
        self.body = io.BytesIO(body)
        self.timeouts = []
        self.fp = SimpleNamespace(raw=SimpleNamespace(_sock=self))
        self.requests = []

    def settimeout(self, timeout):
        assert 0 < timeout <= 30
        self.timeouts.append(timeout)

    def read1(self, size):
        assert 0 < size <= download.CHUNK
        self.requests.append(size)
        return self.body.read(size)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


@pytest.fixture(autouse=True)
def sandbox(monkeypatch, tmp_path):
    # Even tests of early failures cannot touch the default models path or network.
    root = tmp_path.resolve()
    monkeypatch.setattr(download, "ROOT", root)
    monkeypatch.setattr(download, "SPEC", root / "download.json")
    monkeypatch.setattr(download, "DEST", root / "snapshot")
    monkeypatch.setattr(
        download.shutil, "disk_usage", lambda _: SimpleNamespace(free=100 * 1024**3)
    )
    network = Mock(side_effect=AssertionError("real network is forbidden"))
    monkeypatch.setattr(download.urllib.request, "urlopen", network)
    return root


@pytest.fixture
def snapshot(sandbox, monkeypatch):
    bodies = {path: f"public fixture {path}".encode() for path in sorted(download.FILES)}
    items = []
    for index, (path, body) in enumerate(bodies.items()):
        algorithm = "sha256" if index % 2 else "git-blob-sha1"
        digest = (
            hashlib.sha256(body).hexdigest()
            if algorithm == "sha256"
            else hashlib.sha1(f"blob {len(body)}\0".encode() + body).hexdigest()
        )
        items.append({"path": path, "size": len(body), "algorithm": algorithm, "digest": digest})
    spec = {"repo_id": download.REPO, "revision": download.REVISION, "files": items}
    download.SPEC.write_text(json.dumps(spec))
    calls, responses = [], []

    def urlopen(url, *, timeout):
        prefix = f"https://huggingface.co/{download.REPO}/resolve/{download.REVISION}/"
        assert url.startswith(prefix)
        assert 0 < timeout <= 30
        name = url.removeprefix(prefix)
        assert name in bodies
        calls.append(name)
        response = Response(bodies[name])
        responses.append(response)
        return response

    monkeypatch.setattr(download.urllib.request, "urlopen", urlopen)
    return SimpleNamespace(spec=spec, bodies=bodies, calls=calls, responses=responses)


def install_complete(snapshot):
    for name, body in snapshot.bodies.items():
        path = download.DEST / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)


def first_target(snapshot):
    return download.DEST / snapshot.spec["files"][0]["path"]


def set_free(monkeypatch, free):
    monkeypatch.setattr(download.shutil, "disk_usage", lambda _: SimpleNamespace(free=free))


def test_download_and_immutable_receipt_rerun(snapshot, capsys):
    download.main()
    assert snapshot.calls == list(snapshot.bodies)
    receipt = download.DEST / "verified-manifest.json"
    content, before = receipt.read_bytes(), receipt.stat()
    manifest = json.loads(content)
    assert manifest["repo_id"] == download.REPO
    assert manifest["revision"] == download.REVISION
    assert manifest["files"] == [
        {"path": name, "size": len(body), "sha256": hashlib.sha256(body).hexdigest()}
        for name, body in snapshot.bodies.items()
    ]
    download.main()
    assert len(snapshot.calls) == len(snapshot.bodies)
    assert receipt.read_bytes() == content
    assert receipt.stat().st_ino == before.st_ino
    assert receipt.stat().st_mtime_ns == before.st_mtime_ns
    assert all(response.requests and response.timeouts for response in snapshot.responses)
    assert capsys.readouterr().out.count("PASS:") == 2
    assert not list(download.DEST.rglob("*.part"))


@pytest.mark.parametrize("kind", ["fifo", "symlink", "dangling", "directory"])
def test_digest_rejects_special_files_before_open(sandbox, monkeypatch, kind):
    path = sandbox / "asset"
    if kind == "fifo":
        os.mkfifo(path)
    elif kind in {"symlink", "dangling"}:
        referent = sandbox / "outside"
        if kind == "symlink":
            referent.write_bytes(b"safe")
        path.symlink_to(referent)
    else:
        path.mkdir()
    real_open = os.open

    def guarded_open(name, *args, **kwargs):
        assert name != path.name, "non-regular files must not be opened"
        return real_open(name, *args, **kwargs)

    monkeypatch.setattr(download.os, "open", guarded_open)
    with pytest.raises(download.DownloadError, match="regular file"):
        download.digests(path, 4)


def test_fifo_rejection_has_process_timeout(sandbox):
    path = sandbox / "fifo"
    os.mkfifo(path)
    code = (
        "import importlib.util, pathlib, sys; "
        "s=importlib.util.spec_from_file_location('download',sys.argv[1]); "
        "m=importlib.util.module_from_spec(s); s.loader.exec_module(m); "
        "m.ROOT=pathlib.Path(sys.argv[2]).parent; m.MIN_FREE=0; "
        "m.digests(pathlib.Path(sys.argv[2]),4)"
    )
    result = subprocess.run(
        [sys.executable, "-B", "-c", code, str(SCRIPT), str(path)],
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert result.returncode == 1
    assert "not a regular file" in result.stderr


@pytest.mark.parametrize("kind", ["fifo", "symlink", "regular"])
def test_replacement_between_lstat_and_open(sandbox, monkeypatch, kind):
    path = sandbox / "asset"
    path.write_bytes(b"data")
    real_open = os.open

    def replaced_open(name, flags, *args, **kwargs):
        if name == path.name:
            path.rename(sandbox / "original")
            if kind == "fifo":
                os.mkfifo(path)
            elif kind == "symlink":
                path.symlink_to(sandbox / "original")
            else:
                path.write_bytes(b"data")
            assert flags & os.O_NOFOLLOW
            assert flags & os.O_NONBLOCK
        return real_open(name, flags, *args, **kwargs)

    monkeypatch.setattr(download.os, "open", replaced_open)
    with pytest.raises((download.DownloadError, OSError)):
        download.digests(path, 4)


@pytest.mark.parametrize("mutation", ["grow", "truncate", "mtime", "same_size", "replace"])
def test_hash_rejects_mutations(sandbox, monkeypatch, mutation):
    path = sandbox / "asset"
    path.write_bytes(b"data")
    initial = path.stat()
    real_read = os.read
    changed = False

    def mutate(descriptor, size):
        nonlocal changed
        data = real_read(descriptor, size)
        if not changed:
            changed = True
            if mutation == "grow":
                path.write_bytes(b"dataMORE")
            elif mutation == "truncate":
                path.write_bytes(b"")
            elif mutation == "mtime":
                os.utime(path, ns=(initial.st_atime_ns, initial.st_mtime_ns + 10**9))
            elif mutation == "same_size":
                path.write_bytes(b"evil")
                os.utime(path, ns=(initial.st_atime_ns, initial.st_mtime_ns))
            else:
                path.rename(sandbox / "original")
                path.write_bytes(b"data")
        return data

    monkeypatch.setattr(download.os, "read", mutate)
    with pytest.raises(download.DownloadError, match="changed during"):
        download.digests(path, 4)


def test_hash_is_streaming_and_size_checked_before_read(sandbox, monkeypatch):
    path = sandbox / "asset"
    body = b"x" * (download.CHUNK + 7)
    path.write_bytes(body)
    real_read = os.read
    reads = []

    def measured(descriptor, size):
        reads.append(size)
        return real_read(descriptor, size)

    monkeypatch.setattr(download.os, "read", measured)
    assert download.digests(path, len(body)) == (
        hashlib.sha256(body).hexdigest(),
        hashlib.sha1(f"blob {len(body)}\0".encode() + body).hexdigest(),
    )
    assert reads == [download.CHUNK, 7]
    reads.clear()
    with pytest.raises(download.DownloadError, match="size mismatch"):
        download.digests(path, len(body) - 1)
    assert reads == []


@pytest.mark.parametrize("kind", ["fifo", "symlink", "dangling", "different", "directory"])
def test_existing_receipt_preserved_and_never_followed(snapshot, sandbox, kind):
    install_complete(snapshot)
    path = download.DEST / "verified-manifest.json"
    outside = sandbox / "outside"
    outside.write_bytes(b"private untouched content")
    if kind == "fifo":
        os.mkfifo(path)
    elif kind in {"symlink", "dangling"}:
        path.symlink_to(outside if kind == "symlink" else sandbox / "missing")
    elif kind == "directory":
        path.mkdir()
    else:
        path.write_bytes(b"earlier receipt must survive")
    before = path.lstat()
    assert download._run() == 1
    assert path.lstat().st_ino == before.st_ino
    assert stat.S_IFMT(path.lstat().st_mode) == stat.S_IFMT(before.st_mode)
    if kind == "different":
        assert path.read_bytes() == b"earlier receipt must survive"
    assert outside.read_bytes() == b"private untouched content"
    assert snapshot.calls == []


def test_receipt_create_race_does_not_overwrite(snapshot, sandbox, monkeypatch):
    install_complete(snapshot)
    path = download.DEST / "verified-manifest.json"
    outside = sandbox / "outside"
    outside.write_bytes(b"untouched")
    real_open = os.open

    def replaced_open(name, flags, *args, **kwargs):
        if name == path.name and flags & os.O_CREAT:
            path.symlink_to(outside)
        return real_open(name, flags, *args, **kwargs)

    monkeypatch.setattr(download.os, "open", replaced_open)
    with pytest.raises(download.DownloadError, match="regular file"):
        download.main()
    assert path.is_symlink()
    assert outside.read_bytes() == b"untouched"


@pytest.mark.parametrize("failure", ["short", "hash", "oversize", "network", "write", "hash_io"])
def test_own_partial_is_cleaned_on_all_failures(snapshot, monkeypatch, failure):
    target = first_target(snapshot)
    name = snapshot.spec["files"][0]["path"]
    original = snapshot.bodies[name]
    if failure == "short":
        snapshot.bodies[name] = original[:-1]
    elif failure == "hash":
        snapshot.bodies[name] = b"X" * len(original)
    elif failure == "oversize":
        snapshot.bodies[name] = original + b"X"
    elif failure == "network":
        monkeypatch.setattr(download.urllib.request, "urlopen", Mock(side_effect=socket.timeout()))
    elif failure == "write":
        real_fdopen = os.fdopen

        class BrokenSink:
            def __init__(self, descriptor):
                self.sink = real_fdopen(descriptor, "wb", buffering=0)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.sink.close()

            def write(self, _):
                raise OSError("private disk detail")

        monkeypatch.setattr(
            download.os, "fdopen", lambda descriptor, *a, **kw: BrokenSink(descriptor)
        )
    else:
        original_hash = download._hash

        def failed_hash(path, *args):
            if path.name.endswith(".part"):
                raise OSError("private path")
            return original_hash(path, *args)

        monkeypatch.setattr(download, "_hash", failed_hash)
    with pytest.raises((download.DownloadError, OSError)):
        download.main()
    assert not target.exists()
    assert not target.with_name(target.name + ".part").exists()
    assert not (download.DEST / "verified-manifest.json").exists()
    # A failed response must not leave a partial blocking a corrected rerun.
    if failure in {"short", "hash", "oversize"}:
        snapshot.bodies[name] = original
        download.main()
        assert target.read_bytes() == original


@pytest.mark.parametrize("kind", ["file", "fifo", "symlink", "directory"])
def test_preexisting_partial_is_retained_with_clear_error(snapshot, sandbox, kind):
    target = first_target(snapshot)
    partial = target.with_name(target.name + ".part")
    partial.parent.mkdir(parents=True)
    if kind == "fifo":
        os.mkfifo(partial)
    elif kind == "symlink":
        partial.symlink_to(sandbox / "missing")
    elif kind == "directory":
        partial.mkdir()
    else:
        partial.write_bytes(b"earlier work")
    before = partial.lstat()
    with pytest.raises(download.DownloadError, match="existing .part requires manual inspection"):
        download.main()
    assert partial.lstat().st_ino == before.st_ino
    if kind == "file":
        assert partial.read_bytes() == b"earlier work"
    assert snapshot.calls == []


def test_partial_creation_race_does_not_remove_earlier_work(snapshot, monkeypatch):
    target = first_target(snapshot)
    partial = target.with_name(target.name + ".part")
    real_open = os.open

    def racing_open(name, flags, *args, **kwargs):
        if name == partial.name and flags & os.O_CREAT:
            partial.write_bytes(b"someone else's work")
        return real_open(name, flags, *args, **kwargs)

    monkeypatch.setattr(download.os, "open", racing_open)
    with pytest.raises(download.DownloadError, match="existing .part"):
        download.main()
    assert partial.read_bytes() == b"someone else's work"


def test_publication_refuses_existing_target(snapshot, monkeypatch):
    target = first_target(snapshot)
    real_link = os.link

    def racing_link(*args, **kwargs):
        target.write_bytes(b"earlier target")
        return real_link(*args, **kwargs)

    monkeypatch.setattr(download.os, "link", racing_link)
    with pytest.raises(FileExistsError):
        download.main()
    assert target.read_bytes() == b"earlier target"
    assert not target.with_name(target.name + ".part").exists()


def test_disk_preflight_counts_only_missing_files(snapshot, monkeypatch):
    install_complete(snapshot)
    missing = first_target(snapshot)
    size = missing.stat().st_size
    missing.unlink()
    # Simulate allocation so the post-download reserve check sees its real cost.
    free = download.MIN_FREE + size + 4096
    set_free(monkeypatch, free)
    download.main()
    assert snapshot.calls == [snapshot.spec["files"][0]["path"]]


def test_complete_snapshot_with_existing_receipt_needs_no_download_reserve(snapshot, monkeypatch):
    install_complete(snapshot)
    download.main()
    set_free(monkeypatch, download.MIN_FREE)
    download.main()
    assert snapshot.calls == []


def test_initial_disk_shortfall_prevents_network(snapshot, monkeypatch):
    total = sum(item["size"] for item in snapshot.spec["files"])
    set_free(monkeypatch, download.MIN_FREE + total - 1)
    with pytest.raises(download.DownloadError, match="disk reserve"):
        download.main()
    assert snapshot.calls == []
    assert not download.DEST.exists()


def test_chunk_space_is_reserved_before_write(snapshot, monkeypatch):
    class ShrinkingDisk(Response):
        def read1(self, size):
            chunk = super().read1(size)
            set_free(monkeypatch, download.MIN_FREE + len(chunk) - 1)
            return chunk

    body = next(iter(snapshot.bodies.values()))
    monkeypatch.setattr(download.urllib.request, "urlopen", lambda *a, **kw: ShrinkingDisk(body))
    writes = Mock(side_effect=AssertionError("must reject before writing"))
    real_fdopen = os.fdopen

    class Sink:
        def __init__(self, descriptor):
            self.file = real_fdopen(descriptor, "wb", buffering=0)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.file.close()

        write = writes

    monkeypatch.setattr(download.os, "fdopen", lambda descriptor, *a, **kw: Sink(descriptor))
    with pytest.raises(download.DownloadError, match="disk reserve"):
        download.main()
    writes.assert_not_called()
    assert not list(download.DEST.rglob("*.part"))


@pytest.mark.parametrize("stage", ["read", "hash", "after_download", "receipt", "success"])
def test_deadline_and_disk_failures_cannot_pass(snapshot, monkeypatch, capsys, stage):
    now = [0.0]
    monkeypatch.setattr(download.time, "monotonic", lambda: now[0])
    if stage == "read":

        class LateRead(Response):
            def read1(self, size):
                chunk = super().read1(size)
                now[0] = download.MAX_SECONDS
                return chunk

        body = next(iter(snapshot.bodies.values()))
        monkeypatch.setattr(download.urllib.request, "urlopen", lambda *a, **kw: LateRead(body))
    elif stage == "hash":
        install_complete(snapshot)
        original_read = os.read

        def late_hash(descriptor, size):
            chunk = original_read(descriptor, size)
            if size == len(next(iter(snapshot.bodies.values()))):
                now[0] = download.MAX_SECONDS
            return chunk

        monkeypatch.setattr(download.os, "read", late_hash)
    elif stage == "after_download":
        original_link = os.link

        def full_disk(*args, **kwargs):
            original_link(*args, **kwargs)
            set_free(monkeypatch, download.MIN_FREE - 1)

        monkeypatch.setattr(download.os, "link", full_disk)
    elif stage == "receipt":
        install_complete(snapshot)
        original_fdopen = os.fdopen

        class LateReceipt:
            def __init__(self, descriptor):
                self.file = original_fdopen(descriptor, "wb", buffering=0)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.file.close()

            def write(self, payload):
                result = self.file.write(payload)
                now[0] = download.MAX_SECONDS
                return result

        monkeypatch.setattr(download.os, "fdopen", lambda fd, *a, **kw: LateReceipt(fd))
    else:
        install_complete(snapshot)
        original_receipt = download._receipt

        def late_success(*args):
            original_receipt(*args)
            now[0] = download.MAX_SECONDS

        monkeypatch.setattr(download, "_receipt", late_success)
    assert download._run() == 1
    captured = capsys.readouterr()
    assert "PASS:" not in captured.out
    assert "deadline" in captured.err or "disk reserve" in captured.err
    assert not list(download.DEST.rglob("*.part"))
    if stage == "receipt":
        assert not (download.DEST / "verified-manifest.json").exists()


def test_socket_timeouts_reduce_to_deadline(snapshot, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(download.time, "monotonic", lambda: now[0])
    response = Response(next(iter(snapshot.bodies.values())))
    original_read = response.read1

    def timed_read(size):
        body = original_read(size)
        now[0] = download.MAX_SECONDS - 0.25
        return body

    response.read1 = timed_read
    monkeypatch.setattr(download.urllib.request, "urlopen", lambda *a, **kw: response)
    # Exercise just one file so the same response needn't serve other assets.
    target = first_target(snapshot)
    download._download(target, snapshot.spec["files"][0], download.Budget())
    assert response.timeouts == [30, 0.25]


@pytest.mark.parametrize("kind", ["destination", "parent", "asset", "fifo_parent"])
def test_default_destination_boundaries(snapshot, sandbox, kind):
    outside = sandbox / "outside"
    outside.mkdir()
    if kind == "destination":
        download.DEST.symlink_to(outside, target_is_directory=True)
    else:
        download.DEST.mkdir()
        if kind == "parent":
            (download.DEST / "onnx").symlink_to(outside, target_is_directory=True)
        elif kind == "fifo_parent":
            os.mkfifo(download.DEST / "onnx")
        else:
            (download.DEST / "onnx").mkdir()
            first_target(snapshot).symlink_to(outside / "missing")
    assert download._run() == 1
    assert list(outside.iterdir()) == []
    assert snapshot.calls == []


@pytest.mark.parametrize(
    "field,value",
    [
        ("repo_id", "other/private"),
        ("revision", "main"),
        ("path", "onnx/../secret"),
        ("path", "onnx/arbitrary.bin"),
        ("path", "onnx//config.json"),
        ("path", "/absolute"),
        ("path", ""),
        ("path", ["onnx/config.json"]),
        ("size", True),
        ("size", 0),
        ("size", -1),
        ("size", 3 * 1024**3 + 1),
        ("algorithm", "sha1"),
        ("algorithm", []),
        ("digest", "private invalid value"),
    ],
)
def test_spec_rejects_unpinned_or_invalid_inputs(snapshot, field, value):
    if field in {"repo_id", "revision"}:
        snapshot.spec[field] = value
    else:
        snapshot.spec["files"][0][field] = value
    download.SPEC.write_text(json.dumps(snapshot.spec))
    with pytest.raises(download.DownloadError):
        download.main()
    assert snapshot.calls == []
    assert not download.DEST.exists()


@pytest.mark.parametrize("kind", ["duplicate", "total", "extra", "missing", "json_duplicate"])
def test_spec_structure_and_total_limits(snapshot, kind):
    if kind == "duplicate":
        snapshot.spec["files"][1] = dict(snapshot.spec["files"][0])
    elif kind == "total":
        snapshot.spec["files"][0]["size"] = download.MAX_BYTES
    elif kind == "extra":
        snapshot.spec["files"][0]["url"] = "https://private.example"
    elif kind == "missing":
        snapshot.spec["files"].pop()
    else:
        download.SPEC.write_text('{"repo_id":"private","repo_id":"other"}')
    if kind != "json_duplicate":
        download.SPEC.write_text(json.dumps(snapshot.spec))
    with pytest.raises(download.DownloadError):
        download.main()
    assert snapshot.calls == []


def test_existing_bad_digest_fails_without_network(snapshot):
    install_complete(snapshot)
    target = first_target(snapshot)
    target.write_bytes(b"X" * target.stat().st_size)
    with pytest.raises(download.DownloadError, match="official digest"):
        download.main()
    assert snapshot.calls == []


def test_errors_do_not_disclose_network_or_local_details(snapshot, monkeypatch, capsys):
    secret = "https://private.example/token?secret=private-123 /Users/private-name"
    monkeypatch.setattr(download.urllib.request, "urlopen", Mock(side_effect=OSError(secret)))
    assert download._run() == 1
    captured = capsys.readouterr()
    assert captured.err == "FAIL: local I/O or HTTPS operation failed\n"
    assert "private" not in captured.out + captured.err


@pytest.mark.parametrize("framing", ["content-length", "chunked", "eof"])
def test_real_http_response_framing_without_network(snapshot, monkeypatch, framing):
    responses = []

    def from_wire(url, *, timeout):
        name = url.split(f"/{download.REVISION}/", 1)[1]
        body = snapshot.bodies[name]
        header = b"HTTP/1.1 200 OK\r\n"
        if framing == "content-length":
            wire = header + f"Content-Length: {len(body)}\r\n\r\n".encode() + body
        elif framing == "chunked":
            wire = (
                header
                + b"Transfer-Encoding: chunked\r\n\r\n"
                + f"{len(body):x}\r\n".encode()
                + body
                + b"\r\n0\r\n\r\n"
            )
        else:
            wire = header + b"\r\n" + body
        stream = io.BytesIO(wire)
        timeouts = []
        stream.raw = SimpleNamespace(_sock=SimpleNamespace(settimeout=timeouts.append))
        response = http.client.HTTPResponse(SimpleNamespace(makefile=lambda _: stream))
        response.begin()
        response.url = url
        responses.append((response, timeouts))
        return response

    monkeypatch.setattr(download.urllib.request, "urlopen", from_wire)
    download.main()
    assert len(responses) == len(snapshot.bodies)
    assert all(response.fp is None and timeouts for response, timeouts in responses)


@pytest.mark.parametrize("phase", ["read", "write", "hash", "receipt", "final"])
def test_disk_reserve_rechecked_through_success(snapshot, monkeypatch, capsys, phase):
    if phase == "read":

        class LowDiskResponse(Response):
            def read1(self, size):
                chunk = super().read1(size)
                set_free(monkeypatch, download.MIN_FREE - 1)
                return chunk

        monkeypatch.setattr(
            download.urllib.request,
            "urlopen",
            lambda *a, **kw: LowDiskResponse(next(iter(snapshot.bodies.values()))),
        )
    elif phase in {"write", "receipt"}:
        if phase == "receipt":
            install_complete(snapshot)
        real_fdopen = os.fdopen

        class LowDiskWrite:
            def __init__(self, descriptor):
                self.file = real_fdopen(descriptor, "wb", buffering=0)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.file.close()

            def write(self, payload):
                written = self.file.write(payload)
                set_free(monkeypatch, download.MIN_FREE - 1)
                return written

        monkeypatch.setattr(download.os, "fdopen", lambda fd, *a, **kw: LowDiskWrite(fd))
    elif phase == "hash":
        install_complete(snapshot)
        original_read = os.read

        def low_disk_hash(descriptor, size):
            chunk = original_read(descriptor, size)
            if size == len(next(iter(snapshot.bodies.values()))):
                set_free(monkeypatch, download.MIN_FREE - 1)
            return chunk

        monkeypatch.setattr(download.os, "read", low_disk_hash)
    else:
        install_complete(snapshot)
        original_receipt = download._receipt

        def low_disk_final(*args):
            original_receipt(*args)
            set_free(monkeypatch, download.MIN_FREE - 1)

        monkeypatch.setattr(download, "_receipt", low_disk_final)
    assert download._run() == 1
    captured = capsys.readouterr()
    assert "disk reserve" in captured.err
    assert "PASS:" not in captured.out
    assert not list(download.DEST.rglob("*.part"))
    if phase == "receipt":
        assert not (download.DEST / "verified-manifest.json").exists()


def test_receipt_write_failure_preserves_preexisting_receipt(snapshot, monkeypatch):
    install_complete(snapshot)
    download.main()
    receipt = download.DEST / "verified-manifest.json"
    old = receipt.read_bytes()
    old_info = receipt.stat()
    # Existing receipts use the read-only verification path, never fdopen/write.
    monkeypatch.setattr(download.os, "fdopen", Mock(side_effect=AssertionError("must not write")))
    download.main()
    assert receipt.read_bytes() == old
    assert receipt.stat().st_ino == old_info.st_ino
    assert receipt.stat().st_mtime_ns == old_info.st_mtime_ns


def test_previous_verified_asset_change_prevents_receipt(snapshot, monkeypatch):
    install_complete(snapshot)
    original_hash = download._hash
    first = first_target(snapshot)
    last = download.DEST / snapshot.spec["files"][-1]["path"]

    def later_mutation(path, *args):
        result = original_hash(path, *args)
        if path == last:
            first.write_bytes(b"X" * first.stat().st_size)
        return result

    monkeypatch.setattr(download, "_hash", later_mutation)
    with pytest.raises(download.DownloadError, match="changed after verification"):
        download.main()
    assert not (download.DEST / "verified-manifest.json").exists()


def test_cleanup_does_not_remove_a_replaced_partial(snapshot, monkeypatch):
    target = first_target(snapshot)
    partial = target.with_name(target.name + ".part")
    saved = download.DEST / "original.part"

    def failed_request(*args, **kwargs):
        partial.rename(saved)
        partial.write_bytes(b"other writer")
        raise OSError("offline failure")

    monkeypatch.setattr(download.urllib.request, "urlopen", failed_request)
    with pytest.raises(OSError):
        download.main()
    assert partial.read_bytes() == b"other writer"
    assert saved.exists()


@pytest.mark.parametrize("operation", ["open", "read"])
def test_total_blocking_call_timeout_even_without_socket_timeout(snapshot, monkeypatch, operation):
    import signal
    import time

    prior_handler = signal.getsignal(signal.SIGALRM)
    original_timeout = download.Budget.timeout
    monkeypatch.setattr(download.Budget, "timeout", lambda self: min(0.02, original_timeout(self)))
    if operation == "open":

        def slow_open(*args, **kwargs):
            time.sleep(1)
            pytest.fail("open must have been interrupted")

        monkeypatch.setattr(download.urllib.request, "urlopen", slow_open)
    else:

        class SlowRead(Response):
            def read1(self, size):
                time.sleep(1)
                pytest.fail("read must have been interrupted")

        monkeypatch.setattr(download.urllib.request, "urlopen", lambda *a, **kw: SlowRead(b""))
    with pytest.raises(download.DownloadError, match="HTTPS operation timed out"):
        download.main()
    assert signal.getsignal(signal.SIGALRM) == prior_handler
    assert signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0)
    assert not list(download.DEST.rglob("*.part"))


def test_timeout_guard_refuses_to_replace_an_existing_alarm(snapshot):
    import signal

    previous = signal.getsignal(signal.SIGALRM)
    signal.setitimer(signal.ITIMER_REAL, 60)
    try:
        with pytest.raises(download.DownloadError, match="unused interval timer"):
            download.main()
        remaining, interval = signal.getitimer(signal.ITIMER_REAL)
        assert 0 < remaining <= 60
        assert interval == 0
        assert signal.getsignal(signal.SIGALRM) == previous
        assert snapshot.calls == []
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def test_late_open_closes_response_and_cleans_partial(snapshot, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(download.time, "monotonic", lambda: now[0])
    response = Response(b"unused")
    response.close = Mock()

    def late_open(*args, **kwargs):
        now[0] = download.MAX_SECONDS
        return response

    monkeypatch.setattr(download.urllib.request, "urlopen", late_open)
    with pytest.raises(download.DownloadError, match="deadline"):
        download.main()
    response.close.assert_called_once()
    assert not list(download.DEST.rglob("*.part"))


@pytest.mark.parametrize("kind", ["fifo", "symlink", "directory"])
def test_local_specification_is_never_followed_or_blocked(snapshot, sandbox, kind):
    download.SPEC.unlink()
    if kind == "fifo":
        os.mkfifo(download.SPEC)
    elif kind == "symlink":
        download.SPEC.symlink_to(sandbox / "missing")
    else:
        download.SPEC.mkdir()
    with pytest.raises(download.DownloadError, match="regular file"):
        download.main()
    assert snapshot.calls == []


def test_partial_hash_replacement_is_not_published(snapshot, monkeypatch):
    original_hash = download._hash
    target = first_target(snapshot)
    partial = target.with_name(target.name + ".part")

    def replaced_hash(path, *args):
        result = original_hash(path, *args)
        if path == partial:
            path.rename(download.DEST / "original.part")
            path.write_bytes(b"replacement")
        return result

    monkeypatch.setattr(download, "_hash", replaced_hash)
    with pytest.raises(download.DownloadError, match="partial changed before publication"):
        download.main()
    assert not target.exists()
    assert partial.read_bytes() == b"replacement"

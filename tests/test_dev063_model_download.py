import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import download_dev063_models as download


class FakeRangeResponse:
    def __init__(self, *, status, content_range, payload):
        self.status = status
        self.headers = {"Content-Range": content_range}
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def read(self, _length):
        return self.payload


def manifest_file(path, payload):
    git_blob = hashlib.sha1(f"blob {len(payload)}\0".encode() + payload).hexdigest()
    return {
        "path": path,
        "size": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "git_blob_sha1": git_blob,
    }


def test_verify_snapshot_checks_every_pinned_file(tmp_path):
    payload = b"tokenizer fixture"
    path = tmp_path / "revision" / "tokenizer.json"
    path.parent.mkdir()
    path.write_bytes(payload)
    git_blob = hashlib.sha1(b"blob 17\0" + payload).hexdigest()
    model = {
        "repo_id": "fixture/model",
        "revision": "a" * 40,
        "files": [
            {
                "path": "tokenizer.json",
                "size": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "git_blob_sha1": git_blob,
            }
        ],
    }

    verified = download.verify_snapshot(path.parent, model)
    assert verified["total_bytes"] == len(payload)
    assert verified["files"][0]["sha256"] == hashlib.sha256(payload).hexdigest()

    path.write_bytes(b"tampered tokenizer")
    with pytest.raises(ValueError, match="size mismatch"):
        download.verify_snapshot(path.parent, model)


def test_worker_receipt_parser_ignores_model_download_progress_lines():
    expected = {"verified_models": [{"repo_id": "fixture/model"}], "pinned_asset_bytes": 17}
    detail = "Fetching 7 files: 100%|##########| 7/7\r\n" + json.dumps(expected, indent=2)

    assert download.worker_result_from_log(detail) == expected


def test_write_all_retries_short_os_writes(monkeypatch):
    payload = b"complete owner marker"
    written = bytearray()
    calls = []

    def short_write(_fd, remaining):
        calls.append(bytes(remaining))
        part = bytes(remaining[:3])
        written.extend(part)
        return len(part)

    monkeypatch.setattr(download.os, "write", short_write)

    download._write_all(123, payload)

    assert bytes(written) == payload
    assert len(calls) > 1


def test_owner_marker_is_not_published_after_incomplete_write(tmp_path, monkeypatch):
    owner = tmp_path / "weight.dev063-incomplete.owner"
    calls = 0

    def fail_after_short_write(_fd, remaining):
        nonlocal calls
        calls += 1
        if calls == 1:
            return min(3, len(remaining))
        raise OSError("simulated disk-full write")

    monkeypatch.setattr(download.os, "write", fail_after_short_write)

    with pytest.raises(OSError, match="disk-full"):
        download._publish_weight_owner(owner, b"complete owner marker")

    assert not owner.exists()
    assert list(tmp_path.glob(f".{owner.name}.*.tmp")) == []


def test_download_preflight_reserves_pinned_file_bytes(tmp_path, monkeypatch):
    models = {
        "small": {
            "repo_id": "fixture/model",
            "revision": "a" * 40,
            "files": [{"size": 2}],
        }
    }
    monkeypatch.setattr(download, "_pinned_models", lambda: (models, 2))
    monkeypatch.setattr(
        download.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(free=download.MIN_FREE_BYTES + 1),
    )

    with pytest.raises(ValueError, match="insufficient disk reserve"):
        download._download(tmp_path / "cache")


def test_download_uses_checked_parallel_ranges_for_pinned_weight(
    tmp_path, monkeypatch
):
    config = b"fixture-config"
    weight = b"0123456789abcdef"
    model = {
        "repo_id": "fixture/model",
        "revision": "a" * 40,
        "files": [manifest_file("config.json", config), manifest_file("model.safetensors", weight)],
    }
    snapshot = tmp_path / "cache" / "models--fixture--model" / "snapshots" / model["revision"]
    calls = []

    def snapshot_download(**kwargs):
        calls.append(kwargs)
        assert kwargs["allow_patterns"] == ["config.json"]
        snapshot.mkdir(parents=True)
        (snapshot / "config.json").write_bytes(config)
        return str(snapshot)

    def urlopen(request, timeout):
        assert timeout == download.RANGE_REQUEST_TIMEOUT_SECONDS
        start, end = map(int, request.get_header("Range")[6:].split("-"))
        return FakeRangeResponse(
            status=206,
            content_range=f"bytes {start}-{end}/{len(weight)}",
            payload=weight[start : end + 1],
        )

    monkeypatch.setattr(download, "_pinned_models", lambda: ({"small": model}, 16))
    monkeypatch.setattr(
        download.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(free=download.MIN_FREE_BYTES + 1024),
    )
    monkeypatch.setattr(download, "RANGE_CHUNK_BYTES", 5)
    monkeypatch.setattr(download, "RANGE_WORKERS", 3)
    monkeypatch.setattr(download, "urlopen", urlopen)
    monkeypatch.setitem(
        __import__("sys").modules,
        "huggingface_hub",
        SimpleNamespace(snapshot_download=snapshot_download),
    )

    result = download._download(tmp_path / "cache")

    assert calls[0]["allow_patterns"] == ["config.json"]
    assert result["verified_models"][0]["total_bytes"] == len(config) + len(weight)
    assert (snapshot / "model.safetensors").read_bytes() == weight


def test_range_downloader_rejects_mismatched_content_range_and_removes_partial(
    tmp_path, monkeypatch
):
    payload = b"0123456789"
    model = {"repo_id": "fixture/model", "revision": "b" * 40}
    item = manifest_file("onnx/model.onnx", payload)
    snapshot = tmp_path / model["revision"]
    snapshot.mkdir()

    monkeypatch.setattr(download, "RANGE_CHUNK_BYTES", 4)
    monkeypatch.setattr(
        download,
        "urlopen",
        lambda request, timeout: FakeRangeResponse(
            status=206,
            content_range="bytes 0-3/999",
            payload=payload[:4],
        ),
    )

    with pytest.raises(ValueError, match="unexpected byte range"):
        download._download_weight_ranges(snapshot, model, item)

    assert not (snapshot / "onnx/model.onnx").exists()
    assert not (snapshot / "onnx/model.onnx.dev063-incomplete").exists()


def test_range_downloader_reuses_verified_huggingface_weight_symlink(
    tmp_path, monkeypatch
):
    payload = b"verified cached weight"
    model = {"repo_id": "fixture/model", "revision": "f" * 40}
    item = manifest_file("model.safetensors", payload)
    snapshot = tmp_path / model["revision"]
    blob = tmp_path / "blobs" / item["sha256"]
    snapshot.mkdir()
    blob.parent.mkdir()
    blob.write_bytes(payload)
    weight = snapshot / item["path"]
    weight.symlink_to(blob)
    monkeypatch.setattr(
        download,
        "_fetch_range",
        lambda *_args: pytest.fail("verified cached weight must be reused"),
    )

    download._download_weight_ranges(snapshot, model, item)

    assert weight.is_symlink()
    assert weight.resolve().read_bytes() == payload


def test_range_downloader_preserves_mismatched_huggingface_weight_symlink(
    tmp_path, monkeypatch
):
    payload = b"verified cached weight"
    model = {"repo_id": "fixture/model", "revision": "1" * 40}
    item = manifest_file("model.safetensors", payload)
    snapshot = tmp_path / model["revision"]
    blob = tmp_path / "blobs" / "different-content"
    snapshot.mkdir()
    blob.parent.mkdir()
    blob.write_bytes(b"X" * len(payload))
    weight = snapshot / item["path"]
    weight.symlink_to(blob)
    monkeypatch.setattr(
        download,
        "_fetch_range",
        lambda *_args: pytest.fail("mismatched cached weight must not be replaced"),
    )

    with pytest.raises(ValueError, match="pinned SHA-256"):
        download._download_weight_ranges(snapshot, model, item)

    assert weight.is_symlink()
    assert blob.read_bytes() == b"X" * len(payload)


def test_range_downloader_rejects_broken_weight_symlink_without_replacing_it(
    tmp_path,
):
    payload = b"verified cached weight"
    model = {"repo_id": "fixture/model", "revision": "2" * 40}
    item = manifest_file("model.safetensors", payload)
    snapshot = tmp_path / model["revision"]
    snapshot.mkdir()
    weight = snapshot / item["path"]
    weight.symlink_to(tmp_path / "missing-blob")

    with pytest.raises(ValueError, match="broken symlink"):
        download._download_weight_ranges(snapshot, model, item)

    assert weight.is_symlink()


def test_range_downloader_retries_only_its_own_interrupted_partial(
    tmp_path, monkeypatch
):
    payload = b"verified model weight"
    model = {"repo_id": "fixture/model", "revision": "c" * 40}
    item = manifest_file("model.safetensors", payload)
    snapshot = tmp_path / model["revision"]
    snapshot.mkdir()
    partial = snapshot / "model.safetensors.dev063-incomplete"
    owner = snapshot / "model.safetensors.dev063-incomplete.owner"
    partial.write_bytes(b"interrupted bytes")
    owner.write_bytes(download._weight_owner_content(model, item))

    def urlopen(request, timeout):
        start, end = map(int, request.get_header("Range")[6:].split("-"))
        return FakeRangeResponse(
            status=206,
            content_range=f"bytes {start}-{end}/{len(payload)}",
            payload=payload[start : end + 1],
        )

    monkeypatch.setattr(download, "RANGE_CHUNK_BYTES", 4)
    monkeypatch.setattr(download, "RANGE_WORKERS", 2)
    monkeypatch.setattr(download, "urlopen", urlopen)

    download._download_weight_ranges(snapshot, model, item)

    assert (snapshot / "model.safetensors").read_bytes() == payload
    assert not partial.exists()
    assert not owner.exists()


def test_range_downloader_cleans_only_matching_orphaned_owner_temps(
    tmp_path, monkeypatch
):
    payload = b"verified model weight"
    model = {"repo_id": "fixture/model", "revision": "e" * 40}
    item = manifest_file("model.safetensors", payload)
    snapshot = tmp_path / model["revision"]
    snapshot.mkdir()
    owner = snapshot / "model.safetensors.dev063-incomplete.owner"
    owner_content = download._weight_owner_content(model, item)
    digest = hashlib.sha256(owner_content).hexdigest()
    orphan = snapshot / f".{owner.name}.{digest}.stale.tmp"
    unrelated = snapshot / f".{owner.name}.unrelated.tmp"
    orphan.write_bytes(b"interrupted owner marker")
    unrelated.write_bytes(b"leave unknown files alone")

    def urlopen(request, timeout):
        start, end = map(int, request.get_header("Range")[6:].split("-"))
        return FakeRangeResponse(
            status=206,
            content_range=f"bytes {start}-{end}/{len(payload)}",
            payload=payload[start : end + 1],
        )

    monkeypatch.setattr(download, "RANGE_CHUNK_BYTES", 4)
    monkeypatch.setattr(download, "RANGE_WORKERS", 2)
    monkeypatch.setattr(download, "urlopen", urlopen)

    download._download_weight_ranges(snapshot, model, item)

    assert (snapshot / item["path"]).read_bytes() == payload
    assert not orphan.exists()
    assert unrelated.read_bytes() == b"leave unknown files alone"


def test_range_downloader_preserves_unowned_partial_file(tmp_path):
    payload = b"model weight"
    model = {"repo_id": "fixture/model", "revision": "d" * 40}
    item = manifest_file("model.safetensors", payload)
    snapshot = tmp_path / model["revision"]
    snapshot.mkdir()
    partial = snapshot / "model.safetensors.dev063-incomplete"
    partial.write_bytes(b"unowned bytes")

    with pytest.raises(ValueError, match="not owned by this pinned download"):
        download._download_weight_ranges(snapshot, model, item)

    assert partial.read_bytes() == b"unowned bytes"


def test_supervisor_terminates_worker_when_disk_reserve_is_breached(
    tmp_path, monkeypatch, capsys
):
    class Child:
        returncode = None

        def poll(self):
            return self.returncode

        def terminate(self):
            self.returncode = -15

        def wait(self, timeout=None):
            return self.returncode

        def kill(self):
            self.returncode = -9

    child = Child()
    disk_values = iter(
        [
            download.MIN_FREE_BYTES * 2,
            download.MIN_FREE_BYTES - 1,
            download.MIN_FREE_BYTES - 1,
        ]
    )
    monkeypatch.setattr(download, "_pinned_models", lambda: ({}, 0))
    monkeypatch.setattr(
        download.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(free=next(disk_values)),
    )
    monkeypatch.setattr(download.subprocess, "Popen", lambda *args, **kwargs: child)
    monkeypatch.setattr(
        download,
        "_sample_rss",
        lambda _pid: pytest.fail("must stop before RSS sampling after disk breach"),
    )

    assert download._supervise(tmp_path / "cache") == 2
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["reason"] == "disk_reserve_breached"
    assert child.returncode == -15


def test_supervisor_monitors_cache_volume_when_cache_is_a_mount_point(
    tmp_path, monkeypatch, capsys
):
    class Child:
        returncode = None

        def poll(self):
            return self.returncode

        def terminate(self):
            self.returncode = -15

        def wait(self, timeout=None):
            return self.returncode

        def kill(self):
            self.returncode = -9

    cache = tmp_path / "mounted-cache"
    cache.mkdir()
    child = Child()
    cache_free = iter(
        [
            download.MIN_FREE_BYTES * 2,
            download.MIN_FREE_BYTES - 1,
            download.MIN_FREE_BYTES - 1,
        ]
    )
    disk_paths = []

    def disk_usage(path):
        path = Path(path)
        disk_paths.append(path)
        free = next(cache_free) if path == cache else download.MIN_FREE_BYTES * 4
        return SimpleNamespace(free=free)

    monkeypatch.setattr(download, "_pinned_models", lambda: ({}, 0))
    monkeypatch.setattr(download.shutil, "disk_usage", disk_usage)
    monkeypatch.setattr(download.subprocess, "Popen", lambda *args, **kwargs: child)
    monkeypatch.setattr(
        download,
        "_sample_rss",
        lambda _pid: pytest.fail("must stop before RSS sampling after cache-volume breach"),
    )

    assert download._supervise(cache) == 2
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["reason"] == "disk_reserve_breached"
    assert child.returncode == -15
    assert disk_paths == [cache, cache, cache]

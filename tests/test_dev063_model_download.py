import hashlib
import json
from types import SimpleNamespace

import pytest

from scripts import download_dev063_models as download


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

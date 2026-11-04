import copy
import hashlib
import json
import os
import stat
import subprocess
import sys

import pytest
from pydantic import ValidationError
from vka_core import model_assets
from vka_core.model_assets import AssetManifest, load_manifest, verify_assets

LIMIT = 3 * 1024**3
CHUNK = 1024**2


@pytest.fixture
def manifest_data():
    return {
        "repo_id": "BAAI/bge-m3",
        "revision": "a0" * 20,
        "files": [
            {"path": "onnx/model.bin", "size": 5, "sha256": hashlib.sha256(b"model").hexdigest()}
        ],
    }


@pytest.fixture
def assets(tmp_path, manifest_data):
    root = tmp_path / "assets"
    (root / "onnx").mkdir(parents=True)
    (root / "onnx/model.bin").write_bytes(b"model")
    return root, AssetManifest.model_validate(manifest_data)


def test_valid_nested_assets_and_relative_root(assets, manifest_data):
    root, _ = assets
    data = copy.deepcopy(manifest_data)
    (root / "config.json").write_bytes(b"{}")
    data["files"].append(
        {"path": "config.json", "size": 2, "sha256": hashlib.sha256(b"{}").hexdigest().upper()}
    )
    result = verify_assets(root.relative_to(root.parent), AssetManifest.model_validate(data))
    assert result == {"file_count": 2, "total_bytes": 7}


@pytest.mark.parametrize("content", [b"MODEL", b"mod", b"models", b""])
def test_tampered_and_wrong_size_files_fail(assets, content):
    root, manifest = assets
    (root / "onnx/model.bin").write_bytes(content)
    with pytest.raises(ValueError, match="^asset verification failed$"):
        verify_assets(root, manifest)


@pytest.mark.parametrize(
    "path",
    [
        "",
        ".",
        "..",
        "../outside",
        "/absolute",
        "//absolute",
        "a/../b",
        "a/./b",
        "a//b",
        "a/",
        "a\\b",
        "C:/file",
        "a b",
        "模型.bin",
        "a\x00b",
        "a\nb",
        "a\tb",
    ],
)
def test_invalid_paths_rejected_without_normalization(manifest_data, path):
    manifest_data["files"][0]["path"] = path
    with pytest.raises(ValidationError):
        AssetManifest.model_validate(manifest_data)


@pytest.mark.parametrize("path", ["model.onnx", ".cache/a_b-9.0", ".../weights", "a/b/c"])
def test_permitted_ascii_paths(manifest_data, path):
    manifest_data["files"][0]["path"] = path
    assert AssetManifest.model_validate(manifest_data).files[0].path == path


@pytest.mark.parametrize("size", [True, False, "5", 5.0, 0, -1, LIMIT + 1])
def test_size_is_strict_and_bounded(manifest_data, size):
    manifest_data["files"][0]["size"] = size
    with pytest.raises(ValidationError):
        AssetManifest.model_validate(manifest_data)


@pytest.mark.parametrize(
    "field,value",
    [
        ("repo_id", ""),
        ("repo_id", "  \n"),
        ("repo_id", "x" * 129),
        ("repo_id", 1),
        ("revision", "A" * 40),
        ("revision", "a" * 39),
        ("revision", "g" * 40),
        ("revision", "a" * 40 + "\n"),
        ("revision", 1),
    ],
)
def test_repository_and_revision_validation(manifest_data, field, value):
    manifest_data[field] = value
    with pytest.raises(ValidationError):
        AssetManifest.model_validate(manifest_data)


@pytest.mark.parametrize("value", ["g" * 64, "a" * 63, "a" * 65, "a" * 64 + "\n", 1])
def test_checksum_validation(manifest_data, value):
    manifest_data["files"][0]["sha256"] = value
    with pytest.raises(ValidationError):
        AssetManifest.model_validate(manifest_data)


@pytest.mark.parametrize("nested", [False, True])
def test_unknown_fields_forbidden(manifest_data, nested):
    target = manifest_data["files"][0] if nested else manifest_data
    target["unknown"] = "private-content"
    with pytest.raises(ValidationError) as error:
        AssetManifest.model_validate(manifest_data)
    assert "private-content" not in str(error.value)


@pytest.mark.parametrize("count", [0, 17])
def test_file_count_limit(manifest_data, count):
    manifest_data["files"] = [dict(manifest_data["files"][0], path=f"f{i}") for i in range(count)]
    with pytest.raises(ValidationError):
        AssetManifest.model_validate(manifest_data)


def test_duplicate_path_and_total_limit(manifest_data):
    manifest_data["files"] *= 2
    with pytest.raises(ValidationError, match="duplicate asset path"):
        AssetManifest.model_validate(manifest_data)
    manifest_data["files"][1] = dict(manifest_data["files"][1], path="other", size=LIMIT)
    with pytest.raises(ValidationError, match="asset total exceeds limit"):
        AssetManifest.model_validate(manifest_data)


def test_total_and_count_boundary_without_large_fixtures(manifest_data):
    manifest_data["files"] = [
        dict(manifest_data["files"][0], path=f"f{i}", size=1) for i in range(16)
    ]
    manifest_data["files"][0]["size"] = LIMIT - 15
    manifest = AssetManifest.model_validate(manifest_data)
    assert len(manifest.files) == 16
    assert sum(item.size for item in manifest.files) == LIMIT


@pytest.mark.parametrize("mutation", ["path", "size", "duplicate", "total"])
def test_mutated_manifest_is_revalidated(assets, mutation):
    root, manifest = assets
    if mutation == "path":
        manifest.files[0].path = "../outside"
    elif mutation == "size":
        manifest.files[0].size = True
    elif mutation == "duplicate":
        manifest.files.append(manifest.files[0])
    else:
        manifest.files.append(manifest.files[0].model_copy(update={"path": "other", "size": LIMIT}))
    with pytest.raises(ValueError, match="^asset verification failed$"):
        verify_assets(root, manifest)


@pytest.mark.parametrize("kind", ["root", "ancestor", "parent", "file", "dangling"])
def test_symlinks_rejected(assets, tmp_path, kind):
    root, manifest = assets
    if kind == "root":
        alias = tmp_path / "alias"
        alias.symlink_to(root, target_is_directory=True)
        root = alias
    elif kind == "ancestor":
        alias = tmp_path / "alias"
        alias.symlink_to(tmp_path, target_is_directory=True)
        root = alias / root.name
    elif kind == "parent":
        (root / "onnx").rename(root / "real")
        (root / "onnx").symlink_to(root / "real", target_is_directory=True)
    else:
        file = root / "onnx/model.bin"
        file.rename(root / "real.bin")
        file.symlink_to(root / ("missing" if kind == "dangling" else "real.bin"))
    with pytest.raises(ValueError, match="^asset verification failed$"):
        verify_assets(root, manifest)


@pytest.mark.parametrize(
    "kind", ["missing", "directory", "parent_file", "root_file", "root_missing"]
)
def test_missing_and_wrong_file_types(assets, kind):
    root, manifest = assets
    file = root / "onnx/model.bin"
    file.unlink()
    if kind == "directory":
        file.mkdir()
    elif kind == "parent_file":
        file.parent.rmdir()
        file.parent.write_bytes(b"model")
    elif kind == "root_file":
        root = file.parent / "file"
        root.write_bytes(b"model")
    elif kind == "root_missing":
        root = root / "missing"
    with pytest.raises(ValueError, match="^asset verification failed$"):
        verify_assets(root, manifest)


@pytest.mark.parametrize("kind", ["file", "parent", "root"])
def test_fifo_does_not_block(assets, kind):
    root, manifest = assets
    file = root / "onnx/model.bin"
    file.unlink()
    if kind == "file":
        os.mkfifo(file)
    elif kind == "parent":
        file.parent.rmdir()
        os.mkfifo(file.parent)
    else:
        file.parent.rmdir()
        root.rmdir()
        os.mkfifo(root)
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; from pathlib import Path; "
                "from vka_core.model_assets import AssetManifest, verify_assets; "
                "verify_assets(Path(sys.argv[1]), AssetManifest.model_validate_json(sys.argv[2]))"
            ),
            str(root),
            manifest.model_dump_json(),
        ],
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert result.returncode == 1
    assert "asset verification failed" in result.stderr
    assert str(root) not in result.stderr


def test_device_is_rejected_before_opening(assets, monkeypatch):
    root, manifest = assets
    real_stat = os.stat

    def device_stat(name, **kwargs):
        if name == "model.bin":
            return os.stat_result((stat.S_IFCHR | 0o600, 0, 0, 1, 0, 0, 5, 0, 0, 0))
        return real_stat(name, **kwargs)

    real_open = os.open

    def checked_open(name, *args, **kwargs):
        assert name != "model.bin", "device must not be opened"
        return real_open(name, *args, **kwargs)

    monkeypatch.setattr(model_assets.os, "stat", device_stat)
    monkeypatch.setattr(model_assets.os, "open", checked_open)
    with pytest.raises(ValueError, match="^asset verification failed$"):
        verify_assets(root, manifest)


@pytest.mark.parametrize("kind", ["parent", "file", "fifo"])
def test_replacement_between_stat_and_open_fails(assets, monkeypatch, kind):
    root, manifest = assets
    real_open = os.open

    def replaced_open(name, flags, *args, **kwargs):
        if kind == "parent" and name == "onnx":
            (root / "onnx").rename(root / "real")
            (root / "onnx").symlink_to(root / "real", target_is_directory=True)
        elif kind != "parent" and name == "model.bin":
            file = root / "onnx/model.bin"
            file.rename(root / "real.bin")
            if kind == "fifo":
                os.mkfifo(file)
                assert flags & os.O_NONBLOCK
            else:
                file.symlink_to(root / "real.bin")
        return real_open(name, flags, *args, **kwargs)

    monkeypatch.setattr(model_assets.os, "open", replaced_open)
    with pytest.raises(ValueError, match="^asset verification failed$"):
        verify_assets(root, manifest)


def test_hash_reads_are_bounded_to_one_mib_and_expected_total(assets, manifest_data, monkeypatch):
    root, _ = assets
    content = b"x" * (CHUNK + 7)
    (root / "onnx/model.bin").write_bytes(content)
    manifest_data["files"][0].update(size=len(content), sha256=hashlib.sha256(content).hexdigest())
    requests = []
    real_read = os.read

    def measured_read(descriptor, size):
        requests.append(size)
        return real_read(descriptor, size)

    monkeypatch.setattr(model_assets.os, "read", measured_read)
    assert verify_assets(root, AssetManifest.model_validate(manifest_data))["total_bytes"] == len(
        content
    )
    assert requests == [CHUNK, 7]


@pytest.mark.parametrize("change", ["grow", "truncate"])
def test_file_changed_during_hash_is_rejected_without_overreading(assets, monkeypatch, change):
    root, manifest = assets
    real_read = os.read
    requests = []

    def changed_read(descriptor, size):
        requests.append(size)
        if change == "grow":
            with (root / "onnx/model.bin").open("ab") as file:
                file.write(b"unexpected")
        else:
            (root / "onnx/model.bin").write_bytes(b"")
        return real_read(descriptor, size)

    monkeypatch.setattr(model_assets.os, "read", changed_read)
    with pytest.raises(ValueError, match="^asset verification failed$"):
        verify_assets(root, manifest)
    assert requests == [5]


def test_size_mismatch_rejected_before_hash_read(assets, monkeypatch):
    root, manifest = assets
    (root / "onnx/model.bin").write_bytes(b"too big")

    def forbidden_read(*args):
        pytest.fail("size mismatch must fail before reading asset bytes")

    monkeypatch.setattr(model_assets.os, "read", forbidden_read)
    with pytest.raises(ValueError, match="^asset verification failed$"):
        verify_assets(root, manifest)


def test_load_manifest_valid_json(tmp_path, manifest_data):
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest_data))
    assert load_manifest(path) == AssetManifest.model_validate(manifest_data)


@pytest.mark.parametrize("raw", [b'{"repo_id":"one","repo_id":"two"}', b"\xff", b"{", b"[]"])
def test_load_manifest_errors_do_not_expose_input_or_path(tmp_path, raw):
    path = tmp_path / "private-manifest.json"
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="^invalid asset manifest$"):
        load_manifest(path)


@pytest.mark.parametrize("kind", ["missing", "symlink", "directory"])
def test_load_manifest_rejects_invalid_file_types(tmp_path, kind):
    path = tmp_path / "private-manifest.json"
    if kind == "symlink":
        path.symlink_to(tmp_path / "missing")
    elif kind == "directory":
        path.mkdir()
    with pytest.raises(ValueError, match="^invalid asset manifest$"):
        load_manifest(path)

"""Upgrade CLI gates and import publication; synthetic files, no services/signals."""

import copy
import hashlib
import importlib.util
import json
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

SPEC = importlib.util.spec_from_file_location(
    "versioned_local", Path(__file__).resolve().parents[1] / "scripts/local_mvp.py"
)
local = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(local)


@pytest.fixture(autouse=True)
def no_services(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected process/database/signal")

    monkeypatch.setattr(local.subprocess, "Popen", forbidden)
    monkeypatch.setattr(local.psycopg, "connect", forbidden)
    monkeypatch.setattr(local.signal, "signal", forbidden)
    monkeypatch.setattr(local.os, "kill", forbidden)
    monkeypatch.setattr(local, "cancellation_signals", nullcontext)
    monkeypatch.setattr(local, "create_root", forbidden)
    monkeypatch.setattr(local, "database", forbidden)
    monkeypatch.setattr(local, "run_command", forbidden)


def artifact(version):
    item = {"sha256": "a" * 64, "bytes": 20}
    return {
        **{
            key: dict(item)
            for key in ("assets", "launcher", "snapshot_helper", "pyproject", "uv_lock")
        },
        "web": {"index.html": dict(item)},
        "python": "3.11.16",
        "installed": {"voice-knowledge-assistant": version, "httpx": "0.28.1"},
    }


@pytest.fixture
def scenario(tmp_path, monkeypatch):
    source, root = tmp_path / "backup", tmp_path / "new-root"
    source.mkdir(mode=0o700)
    dump = source / "database.dump"
    dump.write_bytes(b"synthetic pg dump stub")
    dump.chmod(0o600)
    resources = local.resources()
    migrations = {
        schema: {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in local.files("vka_core").joinpath(folder).iterdir()
            if p.name.endswith(".sql")
        }
        for schema, folder in local.MIGRATIONS.items()
    }
    meta = {
        "format": 3,
        "package_version": "0.26.0",
        "created_at": "2026-11-06T04:00:00+08:00",
        "snapshot_at": "2026-11-05 20:00:00+00",
        "dump": local.sha_file(dump),
        "migrations": migrations,
        "inventory": {"synthetic": True},
        "resources": resources,
        "artifacts": artifact("0.26.0"),
        "elapsed_seconds": 1.0,
        "settings": {
            **{
                k: str(tmp_path / k)
                for k in ("pg_bin", "redis_bin", "web_dist", "model_root", "assets")
            },
            "api_port": 18429,
        },
        "credentials_included": False,
        "external_reconciliation_required": True,
    }
    args = SimpleNamespace(root=root, backup=source, acknowledge_version_change=True, web_dist=None)

    def save():
        path = source / "manifest.json"
        path.write_text(json.dumps(meta))
        path.chmod(0o600)
        args.expected_manifest_sha256 = hashlib.sha256(path.read_bytes()).hexdigest()

    save()
    monkeypatch.setattr(local, "version", lambda name: "0.27.0")
    monkeypatch.setattr(local, "validate_inputs", lambda c, model: None)
    monkeypatch.setattr(local, "artifact_state", lambda c: artifact("0.27.0"))
    return args, meta, save


def test_confirmation_before_reading_private_files(scenario, monkeypatch):
    args, _, _ = scenario
    args.acknowledge_version_change = False
    monkeypatch.setattr(local, "read_private", lambda *a: pytest.fail("must not read"))
    with pytest.raises(local.LocalError, match="version_change_confirmation_required"):
        local.upgrade_restore(args)


def test_digest_mismatch_creates_nothing(scenario):
    args, _, _ = scenario
    args.expected_manifest_sha256 = "0" * 64
    with pytest.raises(local.LocalError, match="backup_manifest_changed"):
        local.upgrade_restore(args)
    assert not args.root.exists()


def test_same_bytes_hashed_and_parsed_then_explicit_handoff(scenario, monkeypatch):
    args, meta, _ = scenario
    original = (args.backup / "manifest.json").read_bytes()
    reads, calls = [], []

    def read_once(path):
        reads.append(path)
        assert len(reads) == 1
        return original

    def capture(source, root, loaded, config, **kwargs):
        calls.append((source, root, loaded, config, kwargs))
        return {"status": "stub_handoff"}

    monkeypatch.setattr(local, "read_private", read_once)
    monkeypatch.setattr(local, "restore_verified", capture)
    assert local.upgrade_restore(args) == {"status": "stub_handoff"}
    assert len(calls) == 1 and calls[0][2] == meta
    assert calls[0][3]["restore_hold"] is True
    assert calls[0][4]["upgrade_receipt"]["backup_manifest_sha256"] == args.expected_manifest_sha256
    assert calls[0][4]["approved_artifacts"] == artifact("0.27.0")
    assert (args.backup / "manifest.json").read_bytes() == original


@pytest.mark.parametrize("drift", ["dependency", "sql", "snapshot", "migration", "metadata"])
def test_known_incompatibility_rejected_before_new_root(scenario, monkeypatch, drift):
    args, meta, save = scenario
    if drift == "dependency":
        meta["artifacts"]["installed"]["httpx"] = "0.1.0"
    elif drift == "snapshot":
        meta["artifacts"]["snapshot_helper"]["sha256"] = "b" * 64
    elif drift == "sql":
        key = next(k for k in meta["resources"] if k.endswith(".sql"))
        meta["resources"][key] = "b" * 64
    elif drift == "migration":
        meta["migrations"] = {}
    else:
        meta["snapshot_at"] = {"private": "must_not_print"}
    save()
    with pytest.raises(local.LocalError):
        local.upgrade_restore(args)
    assert not args.root.exists()


def test_old_restore_keeps_exact_version_gate(scenario, monkeypatch):
    args, _, _ = scenario
    monkeypatch.setattr(local, "upgrade_restore", lambda *a: pytest.fail("no implicit upgrade"))
    with pytest.raises(local.LocalError, match="backup_version_mismatch"):
        local.restore(args)
    assert not args.root.exists()


def test_destination_cannot_modify_backup_directory(scenario):
    args, _, _ = scenario
    args.root = args.backup / "nested"
    with pytest.raises(local.LocalError, match="new_separate_restore_directory_required"):
        local.upgrade_restore(args)
    assert not args.root.exists()


@pytest.mark.parametrize("outcome", ["success", "facts_mismatch", "runtime_drift"])
def test_only_verified_import_can_mark_new_root_ready(scenario, monkeypatch, outcome):
    args, meta, _ = scenario
    current = artifact("0.27.0")
    config = dict(meta["settings"], restore_hold=True, prerequisites=current, ready=False)
    order = []

    def create(root, c):
        root.mkdir(mode=0o700)
        local.write_new(root / "local.json", config)
        return copy.deepcopy(config)

    def verify(conn, m):
        order.append("facts")
        if outcome == "facts_mismatch":
            local.fail("restored_facts_mismatch")

    update = local.update_config

    def publish(root, c):
        assert (root / "upgrade-receipt.json").is_file()
        assert order == ["facts"]
        order.append("ready")
        update(root, c)

    monkeypatch.setattr(local, "create_root", create)
    monkeypatch.setattr(local, "database", lambda *a, **k: nullcontext("123"))
    monkeypatch.setattr(local, "connect", lambda root: nullcontext(object()))
    monkeypatch.setattr(local, "run_command", lambda *a, **k: b"")
    monkeypatch.setattr(local, "binary", lambda c, name: name)
    monkeypatch.setattr(local, "verify_restored", verify)
    monkeypatch.setattr(local, "update_config", publish)
    if outcome == "runtime_drift":
        monkeypatch.setattr(local, "resources", lambda: {"changed": True})
    kwargs = dict(
        upgrade_receipt={"status": "facts_verified"},
        approved_artifacts=current,
        approved_resources=meta["resources"],
    )
    if outcome == "success":
        result = local.restore_verified(args.backup, args.root, meta, config, **kwargs)
        assert result["status"] == "upgraded_stopped_hold"
        saved = local.read_json(args.root / "local.json")
        assert saved["ready"] and saved["restore_hold"]
        assert not (args.root / "restore-input.dump").exists()
        assert order == ["facts", "ready"]
    else:
        with pytest.raises(local.LocalError):
            local.restore_verified(args.backup, args.root, meta, config, **kwargs)
        assert local.read_json(args.root / "local.json")["ready"] is False
        assert not (args.root / "upgrade-receipt.json").exists()

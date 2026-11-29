import importlib.util
import json
from contextlib import nullcontext
from pathlib import Path

import pytest
from vka_core import restore_activation

SPEC = importlib.util.spec_from_file_location(
    "local_restore_activation_cli", Path(__file__).parents[1] / "scripts/local_mvp.py"
)
local = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(local)


@pytest.fixture
def safe_main(monkeypatch):
    monkeypatch.setattr(local, "cancellation_signals", nullcontext)
    monkeypatch.setattr(local.os, "umask", lambda _: None)
    monkeypatch.setattr(local.os, "environ", dict(local.os.environ))


def args_for_review(source, target):
    args = [
        "restore-review",
        "--source-root",
        str(source),
        "--root",
        str(target),
        "--confirm-source-root",
        str(source),
        "--confirm-target-root",
        str(target),
    ]
    for name in (
        "current-source",
        "costs-reviewed",
        "deletions-reviewed",
        "recovery-point",
        "original-retained",
        "unresolved-not-replayed",
    ):
        args.append("--acknowledge-" + name)
    return args


def test_restore_review_writes_private_confirmation_report_and_keeps_hold(
    monkeypatch, capsys, safe_main, tmp_path
):
    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir(mode=0o700)
    target.mkdir(mode=0o700)
    source_config = {
        "restore_hold": False,
        "system_id": "100",
        "prerequisites": {"assets": "same"},
    }
    target_config = {
        "restore_hold": True,
        "system_id": "200",
        "prerequisites": {"assets": "same"},
    }
    configs = {source: source_config, target: target_config}
    snapshot = {
        "format": "vka-recovery-state-v1",
        "owner_id": "local",
        "instance_id": "11111111-1111-4111-8111-111111111111",
        "captured_at": "2026-11-29T03:00:00+00:00",
        "tables": {
            "accounts": [],
            "months": [],
            "grants": [],
            "operations": [],
            "receipts": [],
            "deletions": [],
            "topics": [],
        },
    }
    from vka_core import recovery_audit

    snapshot["sha256"] = recovery_audit._hash(snapshot)
    monkeypatch.setattr(local, "locked_roots", lambda *roots: nullcontext())
    monkeypatch.setattr(local, "config", lambda root: configs[root])
    monkeypatch.setattr(local, "artifact_state", lambda cfg: cfg["prerequisites"])
    monkeypatch.setattr(local, "_restore_projection", lambda *_: snapshot)

    assert local.main(args_for_review(source, target)) == 0
    result = json.loads(capsys.readouterr().out)
    path = target / "restore-activation.json"
    report = json.loads(path.read_text())
    assert path.stat().st_mode & 0o777 == 0o600
    assert report["phase"] == "prepared"
    assert result["approval_sha256"] == report["approval_sha256"]
    assert result["restore_hold"] is True
    assert source_config["restore_hold"] is False
    assert target_config["restore_hold"] is True


def test_restore_activate_freezes_before_holding_source_and_opening_target(
    monkeypatch, capsys, safe_main, tmp_path
):
    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir(mode=0o700)
    target.mkdir(mode=0o700)
    source_config = {
        "restore_hold": False,
        "system_id": "100",
        "prerequisites": {"assets": "same"},
    }
    target_config = {
        "restore_hold": True,
        "system_id": "200",
        "prerequisites": {"assets": "same"},
    }
    configs = {source: source_config, target: target_config}
    snapshot = {
        "format": "vka-recovery-state-v1",
        "owner_id": "local",
        "instance_id": "11111111-1111-4111-8111-111111111111",
        "captured_at": "2026-11-29T03:00:00+00:00",
        "tables": {
            "accounts": [],
            "months": [],
            "grants": [],
            "operations": [],
            "receipts": [],
            "deletions": [],
            "topics": [],
        },
    }
    from vka_core import recovery_audit

    snapshot["sha256"] = recovery_audit._hash(snapshot)
    report = restore_activation.prepare(
        snapshot,
        snapshot,
        snapshot,
        source_identity={
            "root": str(source),
            "device": source.stat().st_dev,
            "inode": source.stat().st_ino,
            "system_id": "100",
        },
        target_identity={
            "root": str(target),
            "device": target.stat().st_dev,
            "inode": target.stat().st_ino,
            "system_id": "200",
        },
        confirmations={name: True for name in restore_activation.CONFIRMATIONS},
        prepared_at="2026-11-29T03:00:00+00:00",
    )
    local._write_restore_activation(target, report)
    events = []
    monkeypatch.setattr(local, "locked_roots", lambda *roots: nullcontext())
    monkeypatch.setattr(local, "config", lambda root: configs[root])
    monkeypatch.setattr(local, "artifact_state", lambda cfg: cfg["prerequisites"])
    monkeypatch.setattr(local, "_restore_projection", lambda *_: snapshot)
    monkeypatch.setattr(
        local,
        "update_config",
        lambda root, cfg: configs[root].update(cfg),
    )
    monkeypatch.setattr(
        local,
        "_freeze_restore_billing",
        lambda *_: events.append("billing frozen"),
    )

    assert local.main(
        [
            "restore-activate",
            "--root",
            str(target),
            "--confirm-source-root",
            str(source),
            "--confirm-target-root",
            str(target),
            "--expected-approval-sha256",
            report["approval_sha256"],
        ]
    ) == 0
    result = json.loads(capsys.readouterr().out)
    final = json.loads((target / "restore-activation.json").read_text())
    assert events == ["billing frozen"]
    assert source_config["restore_hold"] is True
    assert target_config["restore_hold"] is False
    assert final["phase"] == "activated"
    assert result["provider_authorization_granted"] is False


def test_normal_run_is_blocked_if_activation_was_interrupted(monkeypatch, tmp_path):
    report = {"phase": "freezing"}
    monkeypatch.setattr(local, "_read_restore_activation", lambda _: (report, "x"))
    monkeypatch.setattr(local, "_assert_restore_activation_identity", lambda *args: None)
    with pytest.raises(local.LocalError, match="restore_activation_recovery_required"):
        local._assert_restore_activation_launch_allowed(tmp_path, {"restore_hold": True})


def test_activation_rechecks_the_operator_approval_after_acquiring_root_locks(
    monkeypatch, tmp_path
):
    from types import SimpleNamespace

    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir(mode=0o700)
    target.mkdir(mode=0o700)
    first = {"approval_sha256": "a" * 64, "source_root": str(source)}
    changed = {"approval_sha256": "b" * 64, "source_root": str(source)}
    reports = iter(((first, "1" * 64), (changed, "2" * 64)))
    monkeypatch.setattr(local, "_read_restore_activation", lambda _: next(reports))
    monkeypatch.setattr(local, "locked_roots", lambda *roots: nullcontext())

    with pytest.raises(local.LocalError, match="restore_activation_approval_changed"):
        local.restore_activate(
            SimpleNamespace(
                root=target,
                confirm_source_root=str(source),
                confirm_target_root=str(target),
                expected_approval_sha256=first["approval_sha256"],
            )
        )

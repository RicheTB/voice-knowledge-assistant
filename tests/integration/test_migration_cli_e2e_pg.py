"""Exercise the migration CLI against an isolated synthetic 0.37.0 root."""

import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from vka_core.schema_upgrade import load_source_profile

REPO = Path(__file__).parents[2]
OLD_COMMIT = "79f4783de765abe7b398fca6699b7e6b1b6aa86f"
LOCAL_SCRIPT = REPO / "scripts/local_mvp.py"
CLI_ENTRY = LOCAL_SCRIPT
ACTIVATION_STEPS = (
    "source_config_backup_saved",
    "source_restore_hold_set",
    "target_billing_frozen_grants_disabled",
    "target_restore_hold_cleared",
    "activated_phase_committed",
)
ACTIVATION_BOUNDARIES = (
    "intent_before",
    "intent_after",
    "effect_before",
    "effect_after",
    "marker_before",
    "marker_after",
)


@pytest.fixture
def owned_e2e_area(pg_dsn):
    del pg_dsn  # Require the marked PG17 test harness before creating migration roots.
    pg_ctl = shutil.which("pg_ctl")
    redis = shutil.which("redis-server")
    git = shutil.which("git")
    if not pg_ctl or not redis or not git:
        pytest.skip("PostgreSQL 17, Redis binary and git are required")
    pg_bin = Path(pg_ctl).resolve().parent
    version = subprocess.run(
        [str(pg_bin / "postgres"), "--version"],
        env=_clean_env(),
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    if " 17." not in version:
        pytest.skip("PostgreSQL 17 is required for migration CLI integration")

    base = Path(tempfile.mkdtemp(prefix="vka-pg-dev042-e2e-", dir="/private/tmp"))
    os.chmod(base, 0o700)
    marker = base / "DEV042_E2E_ROOTS"
    marker.touch(mode=0o600)
    web = base / "web"
    web.mkdir(mode=0o700)
    (web / "index.html").write_text("<!doctype html><title>synthetic migration</title>\n")
    os.chmod(web / "index.html", 0o600)
    model_root = base / "models"
    model_root.mkdir(mode=0o700)
    asset_dir = model_root / "onnx"
    asset_dir.mkdir(mode=0o700)
    asset_file = asset_dir / "synthetic-model.bin"
    asset_file.write_bytes(b"synthetic-model-weight\n")
    asset_file.chmod(0o600)
    assets = base / "synthetic-assets.json"
    _write_private_json(
        assets,
        {
            "repo_id": "synthetic/bge-test",
            "revision": "a" * 40,
            "files": [
                {
                    "path": "onnx/synthetic-model.bin",
                    "size": asset_file.stat().st_size,
                    "sha256": _sha256(asset_file),
                }
            ],
        },
    )
    cli_entry = base / "local-cli.py"
    cli_entry.write_text(
        "import hashlib, importlib.util, sys\n"
        "from pathlib import Path\n"
        "import vka_core.embedding_eval as embedding_eval\n"
        "embedding_eval.ASSETS_SHA256 = hashlib.sha256(\n"
        f"    Path({str(assets)!r}).read_bytes()\n"
        ").hexdigest()\n"
        "spec = importlib.util.spec_from_file_location(\n"
        f"    'local_mvp_e2e_cli', {str(LOCAL_SCRIPT)!r}\n"
        ")\n"
        "local = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(local)\n"
        "raise SystemExit(local.main(sys.argv[1:]))\n"
    )
    cli_entry.chmod(0o600)
    source_api_port = _available_tcp_port()
    source = base / "source"
    source_tree = base / "source-037"
    try:
        archive_path = base / "source-037.tar"
        with archive_path.open("wb") as output:
            subprocess.run(
                [git, "archive", "--format=tar", OLD_COMMIT],
                cwd=REPO,
                env=_clean_env(),
                stdout=output,
                check=True,
                timeout=60,
            )
        source_tree.mkdir(mode=0o700)
        with tarfile.open(archive_path) as archive:
            archive.extractall(source_tree, filter="data")
        archive_path.unlink()

        source_init = base / "initialize-source.py"
        source_init.write_text(
            "import hashlib, importlib.util, json, sys\n"
            "from pathlib import Path\n"
            f"root = {str(source)!r}\n"
            f"sys.path.insert(0, {str(source_tree / 'packages/core')!r})\n"
            "import vka_core.embedding_eval as embedding_eval\n"
            "embedding_eval.ASSETS_SHA256 = hashlib.sha256(\n"
            f"    Path({str(assets)!r}).read_bytes()\n"
            ").hexdigest()\n"
            f"path = {str(source_tree / 'scripts/local_mvp.py')!r}\n"
            "spec = importlib.util.spec_from_file_location('old_local_mvp', path)\n"
            "local = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(local)\n"
            "local.validate_inputs = lambda *_a, **_k: None\n"
            "args = type('Args', (), {\n"
            f"'root': __import__('pathlib').Path(root), 'pg_bin': {str(pg_bin)!r},\n"
            f"'redis_bin': {str(Path(redis).resolve())!r}, 'web_dist': {str(web)!r},\n"
            f"'model_root': {str(model_root)!r}, 'assets': {str(assets)!r}, "
            f"'api_port': {source_api_port}\n"
            "})()\n"
            "local.initialize(args)\n"
            "config = local.read_json(__import__('pathlib').Path(root) / 'local.json')\n"
            "config['prerequisites']['installed']['voice-knowledge-assistant'] = '0.37.0'\n"
            "local.update_config(__import__('pathlib').Path(root), config)\n"
            "with local.database(config, verify=False):\n"
            "    with local.connect(__import__('pathlib').Path(root)) as conn:\n"
            "        conn.execute('CREATE SEQUENCE vka_billing.dev042_race_seq CACHE 5')\n"
        )
        source_init.chmod(0o600)
        initialized = _run([sys.executable, str(source_init)], cwd=REPO, timeout=180)
        assert initialized.returncode == 0, (
            f"synthetic source initialization failed: {initialized.stderr.strip()}"
        )
        yield {
            "base": base,
            "source": source,
            "source_tree": source_tree,
            "pg_bin": pg_bin,
            "redis": Path(redis).resolve(),
            "web": web,
            "model_root": model_root,
            "model_file": asset_file,
            "assets": assets,
            "cli_entry": cli_entry,
            "marker": marker,
        }
    finally:
        if source.exists():
            _stop_owned_root(source, pg_bin)
        for target in base.glob("target-*"):
            _stop_owned_root(target, pg_bin)
        _cleanup_owned_e2e_area(base, marker)


@pytest.fixture
def prepared_migration(owned_e2e_area):
    area = owned_e2e_area
    global CLI_ENTRY
    CLI_ENTRY = area["cli_entry"]
    source = area["source"]
    inputs = area["base"] / "inputs"
    inputs.mkdir(mode=0o700)
    preflight = inputs / "preflight.json"
    manifest_path = inputs / "manifest.json"
    dump = inputs / "source.dump"
    privacy = inputs / "privacy-prep.json"
    binding = inputs / "binding.json"

    _cli(
        "inspect-source",
        "--preflight",
        "--source-root",
        source,
        "--output",
        preflight,
    )
    config = json.loads((source / "local.json").read_text())
    _seed_synthetic_billing(area, config)
    inventory = _source_inventory_and_dump(area, config, dump)
    artifacts = _synthetic_source_artifacts(area)
    now = datetime.now(timezone.utc).isoformat()
    manifest = {
        "format": 3,
        "package_version": "0.37.0",
        "created_at": now,
        "snapshot_at": now,
        "dump": _sha256(dump),
        "migrations": load_source_profile()["migrations"],
        "inventory": inventory,
        "resources": {"vka_core/synthetic.py": "a" * 64},
        "artifacts": artifacts,
        "elapsed_seconds": 0.0,
        "settings": {
            key: config[key]
            for key in ("pg_bin", "redis_bin", "web_dist", "model_root", "assets", "api_port")
        },
        "external_reconciliation_required": True,
        "credentials_included": False,
    }
    _write_private_json(manifest_path, manifest)
    _cli(
        "inspect-source",
        "--prepare-cleanup",
        "--source-root",
        source,
        "--preflight-report",
        preflight,
        "--manifest",
        manifest_path,
        "--dump",
        dump,
        "--output",
        privacy,
    )
    _cli(
        "inspect-source",
        "--bind-backup",
        "--source-root",
        source,
        "--preflight-report",
        preflight,
        "--manifest",
        manifest_path,
        "--dump",
        dump,
        "--privacy-projection",
        privacy,
        "--output",
        binding,
    )
    binding_sha = _sha256(binding)
    return {
        **area,
        "preflight": preflight,
        "manifest": manifest_path,
        "dump": dump,
        "privacy": privacy,
        "binding": binding,
        "binding_sha": binding_sha,
    }


def test_migration_cli_abort_and_activation_resume_after_process_crash(prepared_migration):
    from vka_core.migration_receipt import read_receipt
    from vka_core.model_assets import AssetManifest, verify_assets

    area = prepared_migration
    source = area["source"]
    preflight = area["preflight"]
    manifest_path = area["manifest"]
    dump = area["dump"]
    binding = area["binding"]
    binding_sha = area["binding_sha"]

    first = area["base"] / "target-abort"
    restore = _restore_args(
        area, source, first, preflight, manifest_path, dump, binding, binding_sha
    )
    _cli(*restore)
    receipt, digest = read_receipt(first)
    assert receipt["phase"] == "restored"
    migrated = _cli(
        "migrate-sql006", "--root", first, "--expected-receipt-sha256", digest
    )
    receipt, digest = read_receipt(first)
    assert migrated["status"] == "migration_sql006_verified"
    assert receipt["phase"] == "verified"
    assert json.loads((first / "migration-sql006-audit.json").read_text())["status"] == "verified"
    first_report = _cli(
        "migrate-activation-report", "--root", first, "--expected-receipt-sha256", digest
    )
    audit_before_abort = (first / "migration-sql006-audit.json").read_bytes()
    original_source_config = (source / "local.json").read_bytes()
    original_assets = area["assets"].read_bytes()
    alternate_weight = area["model_root"] / "onnx" / "alternate-synthetic-model.bin"
    alternate_weight_bytes = b"alternate-synthetic-model-weight\n"
    alternate_weight.write_bytes(alternate_weight_bytes)
    alternate_weight.chmod(0o600)
    alternate_manifest = json.loads(original_assets)
    alternate_manifest["files"] = [
        {
            "path": "onnx/alternate-synthetic-model.bin",
            "size": len(alternate_weight_bytes),
            "sha256": hashlib.sha256(alternate_weight_bytes).hexdigest(),
        }
    ]
    validated_alternate_manifest = AssetManifest.model_validate(alternate_manifest)
    assert verify_assets(area["model_root"], validated_alternate_manifest) == {
        "file_count": 1,
        "total_bytes": len(alternate_weight_bytes),
    }
    drift_state = _migration_critical_state(source, first)
    try:
        _write_private_json(area["assets"], alternate_manifest)
        drift_activation = _run(
            [
                sys.executable,
                str(CLI_ENTRY),
                "migrate-activate",
                "--root",
                first,
                "--expected-receipt-sha256",
                digest,
                "--expected-report-sha256",
                first_report["report_sha256"],
                "--confirm-target-root",
                first,
            ],
            cwd=REPO,
            timeout=180,
        )
        assert drift_activation.returncode == 2
        assert _stderr_json(drift_activation.stderr)["code"] == (
            "migration_model_assets_unavailable"
        )
        still_verified, still_verified_sha = read_receipt(first)
        assert still_verified["phase"] == "verified"
        assert still_verified_sha == digest
        assert _migration_critical_state(source, first) == drift_state
    finally:
        area["assets"].write_bytes(original_assets)
        area["assets"].chmod(0o600)
    _cli(
        "migrate-abort",
        "--root",
        first,
        "--expected-receipt-sha256",
        digest,
        "--confirm-source-root",
        source,
    )
    aborted, _ = read_receipt(first)
    assert aborted["phase"] == "aborted"
    assert (source / "local.json").read_bytes() == original_source_config
    assert not (source / "migration-admission.json").exists()
    assert json.loads((first / "local.json").read_text())["restore_hold"] is True
    assert (first / "migration-sql006-audit.json").read_bytes() == audit_before_abort
    _assert_cli_rejected("run", "--root", first, "--review-only")

    missing_model = area["base"] / "target-missing-model"
    _cli(
        *_restore_args(
            area, source, missing_model, preflight, manifest_path, dump, binding, binding_sha
        )
    )
    receipt, digest = read_receipt(missing_model)
    _cli("migrate-sql006", "--root", missing_model, "--expected-receipt-sha256", digest)
    receipt, digest = read_receipt(missing_model)
    missing_model_report = _cli(
        "migrate-activation-report",
        "--root",
        missing_model,
        "--expected-receipt-sha256",
        digest,
    )
    source_before_missing_model = (source / "local.json").read_bytes()
    area["model_file"].unlink()
    missing_model_activation = _run(
        [
            sys.executable,
            str(CLI_ENTRY),
            "migrate-activate",
            "--root",
            str(missing_model),
            "--expected-receipt-sha256",
            digest,
            "--expected-report-sha256",
            missing_model_report["report_sha256"],
            "--confirm-target-root",
            str(missing_model),
        ],
        cwd=REPO,
    )
    assert missing_model_activation.returncode == 2
    assert _stderr_json(missing_model_activation.stderr)["code"] == (
        "migration_model_assets_unavailable"
    )
    still_verified, still_verified_sha = read_receipt(missing_model)
    assert still_verified["phase"] == "verified"
    assert still_verified_sha == digest
    assert (source / "local.json").read_bytes() == source_before_missing_model
    assert json.loads((missing_model / "local.json").read_text())["restore_hold"] is True
    _cli(
        "migrate-abort",
        "--root",
        missing_model,
        "--expected-receipt-sha256",
        digest,
        "--confirm-source-root",
        source,
    )
    area["model_file"].write_bytes(b"synthetic-model-weight\n")
    area["model_file"].chmod(0o600)

    second = area["base"] / "target-activate"
    _cli(*_restore_args(area, source, second, preflight, manifest_path, dump, binding, binding_sha))
    receipt, digest = read_receipt(second)
    _cli("migrate-sql006", "--root", second, "--expected-receipt-sha256", digest)
    receipt, digest = read_receipt(second)
    report_result = _cli(
        "migrate-activation-report", "--root", second, "--expected-receipt-sha256", digest
    )
    report_sha = report_result["report_sha256"]
    args = [
        "migrate-activate",
        "--root",
        str(second),
        "--expected-receipt-sha256",
        digest,
        "--expected-report-sha256",
        report_sha,
        "--confirm-target-root",
        str(second),
    ]
    crash = _activation_crash_script(area["base"] / "crash-activation.py", area["assets"])
    crashed = _run([sys.executable, str(crash), *args], cwd=REPO, timeout=180)
    assert crashed.returncode == 86

    pending, pending_sha = read_receipt(second)
    source_after_crash = (source / "local.json").read_bytes()
    assert pending["phase"] == "activation_pending"
    assert pending["activation_steps"]["target_restore_hold_cleared"] is False
    intent = pending["activation_intents"]["target_restore_hold_cleared"]
    assert intent["postcondition_sha256"] != hashlib.sha256(source_after_crash).hexdigest()
    assert json.loads(source_after_crash)["restore_hold"] is True
    assert json.loads((second / "local.json").read_text())["restore_hold"] is False
    assert _assert_cli_rejected(
        "run", "--root", second, "--migration-receipt-sha256", pending_sha
    )["code"] == "migration_root_not_activated"
    area["model_file"].unlink()
    missing_on_resume = _run(
        [
            sys.executable,
            str(CLI_ENTRY),
            "migrate-activate",
            "--root",
            second,
            "--expected-receipt-sha256",
            pending_sha,
            "--expected-report-sha256",
            report_sha,
            "--confirm-target-root",
            second,
        ],
        cwd=REPO,
    )
    assert missing_on_resume.returncode == 2
    assert _stderr_json(missing_on_resume.stderr)["code"] == (
        "migration_model_assets_unavailable"
    )
    still_pending, still_pending_sha = read_receipt(second)
    assert still_pending["phase"] == "activation_pending"
    assert still_pending_sha == pending_sha
    area["model_file"].write_bytes(b"synthetic-model-weight\n")
    area["model_file"].chmod(0o600)
    _assert_cli_rejected("run", "--root", second, "--review-only")

    resumed = _cli(
        "migrate-activate",
        "--root",
        second,
        "--expected-receipt-sha256",
        pending_sha,
        "--expected-report-sha256",
        report_sha,
        "--confirm-target-root",
        second,
    )
    active, _ = read_receipt(second)
    target_config = json.loads((second / "local.json").read_text())
    source_config = json.loads((source / "local.json").read_text())
    assert resumed["status"] == "activated"
    assert active["phase"] == "activated"
    assert all(active["activation_steps"].values())
    assert source_config["restore_hold"] is True
    assert target_config["restore_hold"] is False
    assert json.loads((second / "migration-activation-report.json").read_text())[
        "billing_activation_gates"
    ]["provider_calls_performed"] is False
    assert not _any_pg_running(area["base"])


def test_sql006_commit_interruption_recovers_fail_closed(prepared_migration):
    from vka_core.migration_receipt import read_receipt

    area = prepared_migration
    source = area["source"]
    target = area["base"] / "target-sql006-crash"
    _cli(
        *_restore_args(
            area,
            source,
            target,
            area["preflight"],
            area["manifest"],
            area["dump"],
            area["binding"],
            area["binding_sha"],
        )
    )
    receipt, digest = read_receipt(target)
    assert receipt["phase"] == "restored"
    crash = _sql006_crash_script(area["base"] / "crash-sql006.py", area["assets"])
    result = _run(
        [
            sys.executable,
            crash,
            "migrate-sql006",
            "--root",
            target,
            "--expected-receipt-sha256",
            digest,
        ],
        cwd=REPO,
        timeout=180,
    )
    assert result.returncode == 86

    interrupted, digest = read_receipt(target)
    assert interrupted["phase"] == "migrating"
    assert _assert_cli_rejected(
        "run", "--root", target, "--migration-receipt-sha256", digest
    )["code"] == "migration_root_not_activated"
    recovered = _cli(
        "migrate-recover", "--root", target, "--expected-receipt-sha256", digest
    )
    failed, _ = read_receipt(target)
    marker = json.loads((source / "migration-admission.json").read_text())
    assert recovered["status"] == "migration_interruption_recovered"
    assert failed["phase"] == "failed"
    assert failed["manual_recovery_required"] is True
    assert marker["state"] == "closed"
    assert not _any_pg_running(area["base"])


def test_cleanup_preserves_roots_when_postgres_status_is_unknown(monkeypatch, tmp_path):
    base = tmp_path / "vka-pg-dev042-e2e-unknown-status"
    base.mkdir(mode=0o700)
    marker = base / "DEV042_E2E_ROOTS"
    marker.touch(mode=0o600)
    target = base / "target"
    (target / "pgdata").mkdir(parents=True, mode=0o700)
    monkeypatch.setattr(shutil, "which", lambda _: "/owned/pg_ctl")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=4),
    )

    with pytest.raises(RuntimeError, match="status is unknown"):
        _cleanup_owned_e2e_area(base, marker, allowed_parent=tmp_path)
    assert base.is_dir()
    assert marker.is_file()
    assert (target / "pgdata").is_dir()


def test_backup_binding_rejects_writer_that_commits_before_lock(prepared_migration):
    area = prepared_migration
    report = area["base"] / "race-binding.json"
    script = _bind_backup_race_script(area["base"] / "bind-race.py", area["assets"])
    result = _run(
        [
            sys.executable,
            script,
            "inspect-source",
            "--bind-backup",
            "--source-root",
            area["source"],
            "--preflight-report",
            area["preflight"],
            "--manifest",
            area["manifest"],
            "--dump",
            area["dump"],
            "--privacy-projection",
            area["privacy"],
            "--output",
            report,
        ],
        cwd=REPO,
        timeout=1800,
    )

    assert result.returncode == 2
    assert _stderr_json(result.stderr)["code"] == "source_removals_projection_mismatch"
    assert not report.exists()


@pytest.mark.parametrize("race_kind", ["table", "sequence", "catalog"])
def test_backup_binding_stops_source_writers_waiting_behind_locks(
    prepared_migration, race_kind
):
    area = prepared_migration
    report = area["base"] / "locked-race-binding.json"
    evidence = area["base"] / "locked-race-evidence.json"
    script = _bind_backup_locked_writer_script(
        area["base"] / "bind-locked-race.py",
        area["assets"],
        area["source"],
        evidence,
        race_kind=race_kind,
    )
    result = _run(
        [
            sys.executable,
            script,
            "inspect-source",
            "--bind-backup",
            "--source-root",
            area["source"],
            "--preflight-report",
            area["preflight"],
            "--manifest",
            area["manifest"],
            "--dump",
            area["dump"],
            "--privacy-projection",
            area["privacy"],
            "--output",
            report,
        ],
        cwd=REPO,
        timeout=1800,
    )

    assert result.returncode == 0, result.stderr
    binding = json.loads(result.stdout)
    assert binding["status"] == "source_backup_bound"
    assert json.loads(report.read_text())["status"] == "source_backup_bound"
    race = json.loads(evidence.read_text())
    assert race["final_client_count"] == 0
    assert race["writer_waited_for_bind_lock"] is True
    assert race["writer_waiting_when_fast_stop_starts"] is True
    assert race["writer_outcome"] == "aborted"
    assert race["stop_called_while_lock_connection_open"] is True
    assert race["stop_mode_fast"] is True
    assert race["stop_command_succeeded"] is True
    assert race["pg_stopped_after_bind"] is True
    if race_kind == "table":
        assert race["race_row_exists_after_restart"] is False
    elif race_kind == "sequence":
        assert race["race_sequence_after_restart"] == [1, False]
    else:
        assert race["race_table_exists_after_restart"] is False
    assert race["pg_stopped_after_restart"] is True


def test_backup_binding_rechecks_ddl_committed_during_lock_acquisition(prepared_migration):
    area = prepared_migration
    report = area["base"] / "catalog-window-binding.json"
    script = _bind_backup_catalog_window_script(
        area["base"] / "bind-catalog-window.py", area["assets"]
    )
    result = _run(
        [
            sys.executable,
            script,
            "inspect-source",
            "--bind-backup",
            "--source-root",
            area["source"],
            "--preflight-report",
            area["preflight"],
            "--manifest",
            area["manifest"],
            "--dump",
            area["dump"],
            "--privacy-projection",
            area["privacy"],
            "--output",
            report,
        ],
        cwd=REPO,
        timeout=180,
    )

    assert result.returncode == 2
    assert _stderr_json(result.stderr)["code"] == "source_removals_projection_mismatch"
    assert not report.exists()


@pytest.mark.parametrize(
    ("step", "boundary"),
    [
        (step, boundary)
        for step in ACTIVATION_STEPS
        for boundary in ACTIVATION_BOUNDARIES
    ],
    ids=[
        f"{step}-{boundary}"
        for step in ACTIVATION_STEPS
        for boundary in ACTIVATION_BOUNDARIES
    ],
)
def test_activation_crash_matrix_resumes_forward(prepared_migration, step, boundary):
    from vka_core.migration_receipt import read_receipt

    area = prepared_migration
    source = area["source"]
    target = area["base"] / "target-matrix"
    _cli(
        *_restore_args(
            area,
            source,
            target,
            area["preflight"],
            area["manifest"],
            area["dump"],
            area["binding"],
            area["binding_sha"],
        )
    )
    receipt, digest = read_receipt(target)
    _cli("migrate-sql006", "--root", target, "--expected-receipt-sha256", digest)
    receipt, digest = read_receipt(target)
    report = _cli(
        "migrate-activation-report",
        "--root",
        target,
        "--expected-receipt-sha256",
        digest,
    )
    crash_script = _activation_fault_script(
        area["base"] / f"crash-{step}-{boundary}.py",
        assets=area["assets"],
        source=source,
        target=target,
        step=step,
        boundary=boundary,
    )
    activation_args = [
        "migrate-activate",
        "--root",
        str(target),
        "--expected-receipt-sha256",
        digest,
        "--expected-report-sha256",
        report["report_sha256"],
        "--confirm-target-root",
        str(target),
    ]
    crashed = _run(
        [sys.executable, crash_script, *activation_args], cwd=REPO, timeout=180
    )
    assert crashed.returncode == 86, crashed.stderr

    interrupted, interrupted_sha = read_receipt(target)
    if interrupted["phase"] == "activation_pending":
        if boundary == "marker_after" and step != "activated_phase_committed":
            assert interrupted["activation_steps"][step] is True
        else:
            assert interrupted["activation_steps"][step] is False
        assert _assert_cli_rejected(
            "run", "--root", target, "--migration-receipt-sha256", interrupted_sha
        )["code"] == "migration_root_not_activated"
        if (
            step == "target_restore_hold_cleared"
            and interrupted["activation_intents"][step] is not None
        ):
            _assert_target_admission_intent_matches_open_config(interrupted, target)
        if (
            step == "target_billing_frozen_grants_disabled"
            and boundary == "effect_after"
        ):
            billing_after_crash = _target_billing_projection(target)
            _assert_synthetic_billing_changed_once(billing_after_crash)
            state_before_abort = _migration_critical_state(source, target)
            abort_result = _run(
                [
                    sys.executable,
                    str(CLI_ENTRY),
                    "migrate-abort",
                    "--root",
                    target,
                    "--expected-receipt-sha256",
                    interrupted_sha,
                    "--confirm-source-root",
                    source,
                ],
                cwd=REPO,
                timeout=60,
            )
            assert abort_result.returncode == 2
            assert _stderr_json(abort_result.stderr)["code"] == (
                "migration_abort_phase_rejected"
            )
            assert _migration_critical_state(source, target) == state_before_abort
            assert _target_billing_projection(target) == billing_after_crash
    else:
        assert step == "activated_phase_committed"
        assert interrupted["phase"] == "activated"
        assert all(interrupted["activation_steps"].values())

    _cli(
        "migrate-activate",
        "--root",
        target,
        "--expected-receipt-sha256",
        interrupted_sha,
        "--expected-report-sha256",
        report["report_sha256"],
        "--confirm-target-root",
        target,
    )
    active, _ = read_receipt(target)
    assert active["phase"] == "activated"
    assert all(active["activation_steps"].values())
    assert json.loads((source / "local.json").read_text())["restore_hold"] is True
    assert json.loads((target / "local.json").read_text())["restore_hold"] is False
    if step == "target_billing_frozen_grants_disabled" and boundary == "effect_after":
        _assert_synthetic_billing_changed_once(_target_billing_projection(target))
    assert not _any_pg_running(area["base"])


def _restore_args(area, source, target, preflight, manifest, dump, binding, binding_sha):
    return [
        "migrate-restore",
        "--source-root",
        source,
        "--root",
        target,
        "--preflight-report",
        preflight,
        "--manifest",
        manifest,
        "--dump",
        dump,
        "--binding-report",
        binding,
        "--expected-binding-sha256",
        binding_sha,
        "--pg-bin",
        area["pg_bin"],
        "--redis-bin",
        area["redis"],
        "--web-dist",
        area["web"],
        "--model-root",
        area["model_root"],
        "--assets",
        area["assets"],
        "--api-port",
        str(_available_tcp_port()),
    ]


def _available_tcp_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _seed_synthetic_billing(area, config):
    import importlib.util

    spec = importlib.util.spec_from_file_location("local_mvp_seed_billing", LOCAL_SCRIPT)
    local = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(local)
    source = area["source"]
    _, _, _, source_spec, _ = local._source_binding_identity(source)
    with local.source_database(source_spec, config["pg_config"]) as conn:
        with conn.transaction():
            conn.execute(
                "INSERT INTO vka_chat.owner_context(owner_id) VALUES ('synthetic-owner')"
            )
            conn.execute(
                "INSERT INTO vka_vector.scopes(owner_id,scope_id) "
                "VALUES ('synthetic-owner','synthetic-topic')"
            )
            conn.execute(
                "INSERT INTO vka_billing.accounts "
                "(owner_id,version,monthly_limit_microusd,frozen) "
                "VALUES ('synthetic-owner',7,100000,false)"
            )
            conn.execute(
                "INSERT INTO vka_billing.grants "
                "(owner_id,topic_id,version,active,spec,expires_at) "
                "VALUES ('synthetic-owner','synthetic-topic',11,true,"
                "'{\"kind\":\"synthetic\",\"budget_microusd\":1000}'::jsonb,"
                "'2099-01-01T00:00:00Z'::timestamptz)"
            )


def _target_billing_projection(target):
    import importlib.util

    from vka_core.migration_receipt import read_receipt

    spec = importlib.util.spec_from_file_location("local_mvp_read_billing", LOCAL_SCRIPT)
    local = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(local)
    receipt, digest = read_receipt(target)
    config = local._activation_target_config(target, receipt, digest)
    with local._migration_root_database(
        target, config, receipt["target_system_id"], final_admission=False
    ) as (conn, _admission):
        return local._migration_billing_projection(conn)


def _assert_synthetic_billing_changed_once(projection):
    assert len(projection["accounts"]) == 1
    account = projection["accounts"][0]
    assert account["owner_id"] == "synthetic-owner"
    assert account["frozen"] is True
    assert account["version"] == 8
    assert len(projection["grants"]) == 1
    grant = projection["grants"][0]
    assert grant["owner_id"] == "synthetic-owner"
    assert grant["topic_id"] == "synthetic-topic"
    assert grant["active"] is False
    assert grant["version"] == 12


def _migration_critical_state(source, target):
    def read_optional(path):
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return None

    return {
        "receipt": (target / "migration-state.json").read_bytes(),
        "source_config": (source / "local.json").read_bytes(),
        "source_backup": read_optional(source / "migration-original-local.json"),
        "source_admission": read_optional(source / "migration-admission.json"),
        "target_config": (target / "local.json").read_bytes(),
        "target_audit": read_optional(target / "migration-sql006-audit.json"),
        "target_activation_report": read_optional(
            target / "migration-activation-report.json"
        ),
    }


def _assert_target_admission_intent_matches_open_config(receipt, target):
    import importlib.util

    step = "target_restore_hold_cleared"
    target_config = json.loads((target / "local.json").read_text())
    open_config = dict(target_config, restore_hold=False)
    spec = importlib.util.spec_from_file_location("local_mvp_admission_intent", LOCAL_SCRIPT)
    local = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(local)
    expected = local._activation_admission_fingerprint(open_config, True)
    assert receipt["activation_intents"][step]["postcondition_sha256"] == expected


def _source_inventory_and_dump(area, config, dump):
    import importlib.util

    spec = importlib.util.spec_from_file_location("local_mvp_e2e", LOCAL_SCRIPT)
    local = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(local)
    source = area["source"]
    _, _, _, source_spec, _ = local._source_binding_identity(source)
    with local.source_database(source_spec, config["pg_config"]) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        inventory = local.inventory(conn, lock=True)
        conn.rollback()
        env = dict(
            _clean_env(),
            PGHOST=str(source / "socket"),
            PGPORT="5432",
            PGUSER="vka_local",
            PGDATABASE="postgres",
            PGCONNECT_TIMEOUT="3",
        )
        subprocess.run(
            [
                str(area["pg_bin"] / "pg_dump"),
                "--format=custom",
                "--no-owner",
                "--no-acl",
                "--file=" + str(dump),
            ],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
            timeout=180,
        )
    os.chmod(dump, 0o600)
    return inventory


def _synthetic_source_artifacts(area):
    import importlib.util

    spec = importlib.util.spec_from_file_location("local_mvp_artifact_e2e", LOCAL_SCRIPT)
    local = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(local)
    assets = local.public_hash(area["assets"])
    web = {"index.html": local.public_hash(area["web"] / "index.html")}
    digest = "a" * 64
    return {
        "assets": assets,
        "web": web,
        "installed": {"voice-knowledge-assistant": "0.37.0"},
        "python": "3.11.0",
        "launcher": {"sha256": digest, "bytes": 1},
        "snapshot_helper": {"sha256": digest, "bytes": 1},
        "pyproject": {"sha256": digest, "bytes": 1},
        "uv_lock": {"sha256": digest, "bytes": 1},
    }


def _activation_crash_script(path, assets, step="target_restore_hold_cleared"):
    body = "\n".join(
        [
            "import importlib.util, os, sys",
            "import hashlib",
            "from pathlib import Path",
            "import vka_core.embedding_eval as embedding_eval",
            "embedding_eval.ASSETS_SHA256 = hashlib.sha256(",
            f"    Path({str(assets)!r}).read_bytes()",
            ").hexdigest()",
            f"path = {str(LOCAL_SCRIPT)!r}",
            "spec = importlib.util.spec_from_file_location('local_mvp_crash', path)",
            "local = importlib.util.module_from_spec(spec)",
            "spec.loader.exec_module(local)",
            "original = local._mark_activation_step",
            "def injected(root, receipt, digest, step, **kwargs):",
            f"    if step == {step!r}: os._exit(86)",
            "    return original(root, receipt, digest, step, **kwargs)",
            "local._mark_activation_step = injected",
            "raise SystemExit(local.main(sys.argv[1:]))",
        ]
    )
    path.write_text(body + "\n")
    path.chmod(0o600)
    return path


def _activation_fault_script(path, *, assets, source, target, step, boundary):
    body = "\n".join(
        [
            "import hashlib, importlib.util, os, sys",
            "from contextlib import contextmanager",
            "from pathlib import Path",
            "import vka_core.embedding_eval as embedding_eval",
            "embedding_eval.ASSETS_SHA256 = hashlib.sha256(",
            f"    Path({str(assets)!r}).read_bytes()",
            ").hexdigest()",
            f"source_root = Path({str(source)!r})",
            f"target_root = Path({str(target)!r})",
            f"selected_step = {step!r}",
            f"selected_boundary = {boundary!r}",
            f"path = {str(LOCAL_SCRIPT)!r}",
            "spec = importlib.util.spec_from_file_location('local_mvp_activation_fault', path)",
            "local = importlib.util.module_from_spec(spec)",
            "spec.loader.exec_module(local)",
            "def crash(): os._exit(86)",
            "original_store = local._store_activation_intent",
            "def store(root, receipt, digest, step, intent):",
            "    if step == selected_step and selected_boundary == 'intent_before': crash()",
            "    result = original_store(root, receipt, digest, step, intent)",
            "    if step == selected_step and selected_boundary == 'intent_after': crash()",
            "    return result",
            "local._store_activation_intent = store",
            "original_mark = local._mark_activation_step",
            "def mark(root, receipt, digest, step, **kwargs):",
            "    if step == selected_step and selected_boundary == 'marker_before': crash()",
            "    result = original_mark(root, receipt, digest, step, **kwargs)",
            "    if step == selected_step and selected_boundary == 'marker_after': crash()",
            "    return result",
            "local._mark_activation_step = mark",
            "original_write_receipt = local._write_migration_receipt_and_config",
            "def write_receipt(root, receipt, digest):",
            "    final_step = selected_step == 'activated_phase_committed'",
            "    final_write = receipt.get('phase') == 'activated'",
            "    if (",
            "        final_step and final_write and selected_boundary in",
            "        ('effect_before', 'marker_before')",
            "    ):",
            "        crash()",
            "    result = original_write_receipt(root, receipt, digest)",
            "    if (",
            "        final_step and final_write and selected_boundary in",
            "        ('effect_after', 'marker_after')",
            "    ):",
            "        crash()",
            "    return result",
            "local._write_migration_receipt_and_config = write_receipt",
            "if selected_boundary.startswith('effect_') and selected_step in (",
            "    'source_config_backup_saved', 'source_restore_hold_set'",
            "):",
            "    original_write_bytes = local._write_private_bytes",
            "    def write_bytes(path, raw, *, create=False):",
            "        destination = Path(path)",
            "        selected_path = (",
            "            selected_step == 'source_config_backup_saved'",
            "            and destination == source_root / 'migration-original-local.json'",
            "        ) or (",
            "            selected_step == 'source_restore_hold_set'",
            "            and destination == source_root / 'local.json'",
            "        )",
            "        if selected_path and selected_boundary == 'effect_before': crash()",
            "        result = original_write_bytes(path, raw, create=create)",
            "        if selected_path and selected_boundary == 'effect_after': crash()",
            "        return result",
            "    local._write_private_bytes = write_bytes",
            "if (",
            "    selected_step == 'target_billing_frozen_grants_disabled'",
            "    and selected_boundary == 'effect_after'",
            "):",
            "    original_database = local._migration_root_database",
            "    @contextmanager",
            "    def migration_database(root, config, system_id, *, final_admission):",
            "        with original_database(",
            "            root, config, system_id, final_admission=final_admission",
            "        ) as (conn, admission):",
            "            if Path(root) == target_root and not final_admission:",
            "                class TransactionProxy:",
            "                    def __init__(self, connection): self.connection = connection",
            "                    def __getattr__(self, name):",
            "                        return getattr(self.connection, name)",
            "                    def transaction(self, *args, **kwargs):",
            "                        manager = self.connection.transaction(*args, **kwargs)",
            "                        @contextmanager",
            "                        def committed():",
            "                            with manager as transaction:",
            "                                yield transaction",
            "                            crash()",
            "                        return committed()",
            "                yield TransactionProxy(conn), admission",
            "            else:",
            "                yield conn, admission",
            "    local._migration_root_database = migration_database",
            "if (",
            "    selected_step == 'target_billing_frozen_grants_disabled'",
            "    and selected_boundary == 'effect_before'",
            "):",
            "    original_gate = local._migration_billing_activation_gates",
            "    gate_calls = [0]",
            "    def billing_gate(projection):",
            "        gate_calls[0] += 1",
            "        if gate_calls[0] == 2: crash()",
            "        return original_gate(projection)",
            "    local._migration_billing_activation_gates = billing_gate",
            "if (",
            "    selected_step == 'target_restore_hold_cleared'",
            "    and selected_boundary == 'effect_before'",
            "):",
            "    original_database = local._migration_root_database",
            "    @contextmanager",
            "    def migration_database(root, config, system_id, *, final_admission):",
            "        if Path(root) == target_root and final_admission: crash()",
            "        with original_database(",
            "            root, config, system_id, final_admission=final_admission",
            "        ) as value:",
            "            yield value",
            "    local._migration_root_database = migration_database",
            "if (",
            "    selected_step == 'target_restore_hold_cleared'",
            "    and selected_boundary == 'effect_after'",
            "):",
            "    original_update = local.update_config",
            "    def update(root, config):",
            "        result = original_update(root, config)",
            "        if Path(root) == target_root and config.get('restore_hold') is False: crash()",
            "        return result",
            "    local.update_config = update",
            "raise SystemExit(local.main(sys.argv[1:]))",
        ]
    )
    path.write_text(body + "\n")
    path.chmod(0o600)
    return path


def _bind_backup_race_script(path, assets):
    body = "\n".join(
        [
            "import hashlib, importlib.util, sys",
            "from pathlib import Path",
            "import vka_core.embedding_eval as embedding_eval",
            "embedding_eval.ASSETS_SHA256 = hashlib.sha256(",
            f"    Path({str(assets)!r}).read_bytes()",
            ").hexdigest()",
            f"path = {str(LOCAL_SCRIPT)!r}",
            "spec = importlib.util.spec_from_file_location('local_mvp_bind_race', path)",
            "local = importlib.util.module_from_spec(spec)",
            "spec.loader.exec_module(local)",
            "original = local._lock_source_backup_tables",
            "def injected(conn, manifest_inventory):",
            "    with local.psycopg.connect(conn.info.dsn) as writer:",
            "        writer.execute(",
            "            \"INSERT INTO vka_vector.scopes(owner_id,scope_id) \"",
            "            \"VALUES ('race-owner','race-scope')\"",
            "        )",
            "    return original(conn, manifest_inventory)",
            "local._lock_source_backup_tables = injected",
            "raise SystemExit(local.main(sys.argv[1:]))",
        ]
    )
    path.write_text(body + "\n")
    path.chmod(0o600)
    return path


def _bind_backup_catalog_window_script(path, assets):
    body = "\n".join(
        [
            "import hashlib, importlib.util, sys",
            "from pathlib import Path",
            "import vka_core.embedding_eval as embedding_eval",
            "embedding_eval.ASSETS_SHA256 = hashlib.sha256(",
            f"    Path({str(assets)!r}).read_bytes()",
            ").hexdigest()",
            f"path = {str(LOCAL_SCRIPT)!r}",
            "spec = importlib.util.spec_from_file_location('local_mvp_bind_catalog_window', path)",
            "local = importlib.util.module_from_spec(spec)",
            "spec.loader.exec_module(local)",
            "original = local._source_catalog_lock_relations",
            "def inject_catalog_race(conn):",
            "    relations = original(conn)",
            "    with local.psycopg.connect(conn.info.dsn, connect_timeout=3) as writer:",
            "        writer.execute(",
            "            'CREATE TABLE vka_vector.dev042_catalog_window(id int)'",
            "        )",
            "        writer.commit()",
            "    return relations",
            "local._source_catalog_lock_relations = inject_catalog_race",
            "raise SystemExit(local.main(sys.argv[1:]))",
        ]
    )
    path.write_text(body + "\n")
    path.chmod(0o600)
    return path


def _bind_backup_locked_writer_script(path, assets, source, evidence, *, race_kind):
    body = "\n".join(
        [
            "import hashlib, importlib.util, json, subprocess, sys, threading, time",
            "from pathlib import Path",
            "import vka_core.embedding_eval as embedding_eval",
            "embedding_eval.ASSETS_SHA256 = hashlib.sha256(",
            f"    Path({str(assets)!r}).read_bytes()",
            ").hexdigest()",
            f"source_root = Path({str(source)!r})",
            f"evidence_path = Path({str(evidence)!r})",
            f"race_kind = {race_kind!r}",
            "writer_app = 'vka_dev042_bind_share_lock_race'",
            "lock_connection = [None]",
            "lock_backend_pid = [None]",
            "writer_threads = []",
            "state = {",
            "    'final_client_count': None,",
            "    'writer_waited_for_bind_lock': False,",
            "    'writer_waiting_when_fast_stop_starts': False,",
            "    'writer_outcome': None,",
            "    'stop_called_while_lock_connection_open': False,",
            "    'stop_mode_fast': False,",
            "    'stop_command_succeeded': False,",
            "}",
            f"path = {str(LOCAL_SCRIPT)!r}",
            "spec = importlib.util.spec_from_file_location('local_mvp_bind_locked_race', path)",
            "local = importlib.util.module_from_spec(spec)",
            "spec.loader.exec_module(local)",
            "old_config = local.read_json(source_root / 'local.json')",
            "_, _, _, source_spec, _ = local._source_binding_identity(source_root)",
            "original_lock = local._lock_source_backup_tables",
            "def lock_tables(conn, manifest_inventory):",
            "    result = original_lock(conn, manifest_inventory)",
            "    lock_connection[0] = conn",
            "    lock_backend_pid[0] = conn.execute(",
            "        'SELECT pg_backend_pid()'",
            "    ).fetchone()[0]",
            "    return result",
            "local._lock_source_backup_tables = lock_tables",
            "original_count = local._source_database_client_count",
            "def source_client_count(conn, allowed_client_pids=()):",
            "    count = original_count(conn, allowed_client_pids)",
            "    if (",
            "        not allowed_client_pids",
            "        and lock_backend_pid[0] is not None",
            "        and conn.execute('SELECT pg_backend_pid()').fetchone()[0]",
            "        == lock_backend_pid[0]",
            "        and state['final_client_count'] is None",
            "    ):",
            "        state['final_client_count'] = count",
            "        if count == 0:",
            "            dsn = conn.info.dsn",
            "            def try_locked_write():",
            "                try:",
            "                    with local.psycopg.connect(",
            "                        dsn, application_name=writer_app, connect_timeout=3,",
            "                        options='-c lock_timeout=0 -c statement_timeout=300000',",
            "                    ) as writer:",
            "                        if race_kind == 'table':",
            "                            writer.execute(",
            "                                'INSERT INTO vka_vector.scopes(owner_id,scope_id) '",
            "                                'VALUES (%s,%s)',",
            "                                ('lock-race-owner','lock-race-scope'),",
            "                            )",
            "                        elif race_kind == 'sequence':",
            "                            writer.execute(",
            "                                \"SELECT nextval('vka_billing.dev042_race_seq')\"",
            "                            )",
            "                        else:",
            "                            writer.execute(",
            "                                'CREATE TABLE vka_vector.dev042_race_table(id int)'",
            "                            )",
            "                        writer.commit()",
            "                    state['writer_outcome'] = 'committed'",
            "                except Exception as exc:",
            "                    state['writer_outcome'] = 'aborted'",
            "                    state['writer_error_type'] = type(exc).__name__",
            "            thread = threading.Thread(target=try_locked_write, daemon=True)",
            "            writer_threads.append(thread)",
            "            thread.start()",
            "            deadline = time.monotonic() + 10",
            "            while time.monotonic() < deadline:",
            "                conn.execute('SELECT pg_stat_clear_snapshot()')",
            "                waiter = conn.execute(",
            "                    'SELECT wait_event_type FROM pg_stat_activity '",
            "                    'WHERE application_name=%s ORDER BY pid DESC LIMIT 1',",
            "                    (writer_app,),",
            "                ).fetchone()",
            "                if waiter and waiter[0] == 'Lock':",
            "                    state['writer_waited_for_bind_lock'] = True",
            "                    break",
            "                if not thread.is_alive():",
            "                    break",
            "                time.sleep(0.05)",
            "    return count",
            "local._source_database_client_count = source_client_count",
            "original_source_command = local._source_command",
            "def source_command(spec, *args, **kwargs):",
            "    stopping = '-m' in args and 'fast' in args and 'stop' in args",
            "    observe = (",
            "        stopping",
            "        and state['final_client_count'] == 0",
            "        and not state['stop_command_succeeded']",
            "    )",
            "    if observe:",
            "        state['stop_called_while_lock_connection_open'] = (",
            "            lock_connection[0] is not None and not lock_connection[0].closed",
            "        )",
            "        state['stop_mode_fast'] = True",
            "        conn = lock_connection[0]",
            "        if conn is not None and not conn.closed:",
            "            conn.execute('SELECT pg_stat_clear_snapshot()')",
            "            waiter = conn.execute(",
            "                'SELECT wait_event_type FROM pg_stat_activity '",
            "                'WHERE application_name=%s ORDER BY pid DESC LIMIT 1',",
            "                (writer_app,),",
            "            ).fetchone()",
            "            state['writer_waiting_when_fast_stop_starts'] = (",
            "                bool(waiter) and waiter[0] == 'Lock'",
            "            )",
            "    result = original_source_command(spec, *args, **kwargs)",
            "    if observe:",
            "        state['stop_command_succeeded'] = True",
            "    return result",
            "local._source_command = source_command",
            "result_code = local.main(sys.argv[1:])",
            "for thread in writer_threads:",
            "    thread.join(timeout=15)",
            "state['writer_thread_finished'] = all(",
            "    not thread.is_alive() for thread in writer_threads",
            ")",
            "pg_ctl = str(Path(source_spec['pg_bin']) / 'pg_ctl')",
            "def stopped():",
            "    result = subprocess.run(",
            "        [pg_ctl, '-D', source_spec['pgdata'], 'status'],",
            "        env=local.clean_env(), stdin=subprocess.DEVNULL,",
            "        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,",
            "    )",
            "    return result.returncode == 3 and not (",
            "        Path(source_spec['pgdata']) / 'postmaster.pid'",
            "    ).exists()",
            "state['pg_stopped_after_bind'] = stopped()",
            "if result_code == 0 and state['pg_stopped_after_bind']:",
            "    with local.source_database(source_spec, old_config['pg_config']) as conn:",
            "        if race_kind == 'table':",
            "            state['race_row_exists_after_restart'] = conn.execute(",
            "                'SELECT EXISTS (SELECT 1 FROM vka_vector.scopes '",
            "                'WHERE owner_id=%s AND scope_id=%s)',",
            "                ('lock-race-owner','lock-race-scope'),",
            "            ).fetchone()[0]",
            "        elif race_kind == 'sequence':",
            "            state['race_sequence_after_restart'] = list(conn.execute(",
            "                'SELECT last_value,is_called FROM vka_billing.dev042_race_seq'",
            "            ).fetchone())",
            "        else:",
            "            state['race_table_exists_after_restart'] = conn.execute(",
            "                \"SELECT to_regclass('vka_vector.dev042_race_table') IS NOT NULL\"",
            "            ).fetchone()[0]",
            "    state['pg_stopped_after_restart'] = stopped()",
            "evidence_path.write_text(json.dumps(state, sort_keys=True) + '\\n')",
            "evidence_path.chmod(0o600)",
            "valid = (",
            "    result_code == 0",
            "    and state['final_client_count'] == 0",
            "    and state['writer_waited_for_bind_lock']",
            "    and state['writer_waiting_when_fast_stop_starts']",
            "    and state['writer_outcome'] == 'aborted'",
            "    and state['writer_thread_finished']",
            "    and state['stop_called_while_lock_connection_open']",
            "    and state['stop_mode_fast']",
            "    and state['stop_command_succeeded']",
            "    and state['pg_stopped_after_bind']",
            "    and (",
            "        race_kind == 'table'",
            "        and state.get('race_row_exists_after_restart') is False",
            "        or race_kind == 'sequence'",
            "        and state.get('race_sequence_after_restart') == [1, False]",
            "        or race_kind == 'catalog'",
            "        and state.get('race_table_exists_after_restart') is False",
            "    )",
            "    and state.get('pg_stopped_after_restart')",
            ")",
            "raise SystemExit(result_code if valid else 88)",
        ]
    )
    path.write_text(body + "\n")
    path.chmod(0o600)
    return path


def _sql006_crash_script(path, assets):
    body = "\n".join(
        [
            "import hashlib, importlib.util, os, sys",
            "from pathlib import Path",
            "import vka_core.embedding_eval as embedding_eval",
            "embedding_eval.ASSETS_SHA256 = hashlib.sha256(",
            f"    Path({str(assets)!r}).read_bytes()",
            ").hexdigest()",
            f"path = {str(LOCAL_SCRIPT)!r}",
            "spec = importlib.util.spec_from_file_location('local_mvp_sql006_crash', path)",
            "local = importlib.util.module_from_spec(spec)",
            "spec.loader.exec_module(local)",
            "from vka_core.vector_store import VectorRepository",
            "original = VectorRepository.migrate_sql006_on_connection",
            "def injected(conn):",
            "    original(conn)",
            "    os._exit(86)",
            "VectorRepository.migrate_sql006_on_connection = staticmethod(injected)",
            "raise SystemExit(local.main(sys.argv[1:]))",
        ]
    )
    path.write_text(body + "\n")
    path.chmod(0o600)
    return path


def _write_private_json(path, value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    path.write_text(encoded + "\n")
    path.chmod(0o600)


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _clean_env():
    return {"PATH": "/opt/homebrew/bin:/usr/bin:/bin", "LC_ALL": "C", "LANG": "C", "TZ": "UTC"}


def _run(argv, *, cwd, timeout=120):
    return subprocess.run(
        [str(item) for item in argv],
        cwd=cwd,
        env=_clean_env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
        check=False,
    )


def _cli(*args):
    result = _run([sys.executable, str(CLI_ENTRY), *args], cwd=REPO, timeout=1800)
    if result.returncode:
        evidence = ""
        if args and args[0] == "migrate-restore" and "--root" in args:
            root = Path(args[args.index("--root") + 1])
            report = root / "migration-pre-restore-comparison.json"
            if report.is_file():
                evidence = "\ncomparison report: " + report.read_text()
        pytest.fail(
            f"migration CLI failed ({result.returncode}): {result.stderr.strip()}{evidence}"
        )
    return json.loads(result.stdout)


def _assert_cli_rejected(*args):
    result = _run([sys.executable, str(CLI_ENTRY), *args], cwd=REPO, timeout=30)
    assert result.returncode == 2
    return _stderr_json(result.stderr)


def _stderr_json(stderr):
    for line in reversed(stderr.splitlines()):
        if line.startswith("{"):
            return json.loads(line)
    raise AssertionError("migration CLI returned no JSON error response")


def _stop_owned_root(root, pg_bin):
    pgdata = root / "pgdata"
    if not pgdata.exists():
        return
    status = subprocess.run(
        [str(pg_bin / "pg_ctl"), "-D", str(pgdata), "status"],
        env=_clean_env(),
        capture_output=True,
        check=False,
        timeout=10,
    )
    if status.returncode == 0:
        subprocess.run(
            [str(pg_bin / "pg_ctl"), "-D", str(pgdata), "-m", "fast", "-w", "stop"],
            env=_clean_env(),
            capture_output=True,
            check=True,
            timeout=90,
        )
    elif status.returncode != 3:
        raise RuntimeError("owned DEV042 PG status is unknown; preserving scratch root")


def _any_pg_running(base):
    pg_ctl = shutil.which("pg_ctl")
    if not pg_ctl:
        raise RuntimeError("PostgreSQL status cannot be verified; preserving scratch root")
    for pgdata in base.glob("*/pgdata"):
        result = subprocess.run(
            [pg_ctl, "-D", str(pgdata), "status"],
            env=_clean_env(),
            capture_output=True,
            check=False,
            timeout=10,
        )
        if result.returncode == 0:
            return True
        if result.returncode != 3:
            raise RuntimeError("owned DEV042 PG status is unknown; preserving scratch root")
    return False


def _cleanup_owned_e2e_area(base, marker, *, allowed_parent=Path("/private/tmp")):
    base = Path(base)
    marker = Path(marker)
    try:
        info = base.lstat()
        marker_info = marker.lstat()
    except FileNotFoundError:
        return False
    if (
        base.parent == Path(allowed_parent)
        and base.name.startswith("vka-pg-dev042-e2e-")
        and info.st_uid == os.getuid()
        and info.st_mode & 0o777 == 0o700
        and marker_info.st_uid == os.getuid()
        and marker_info.st_mode & 0o777 == 0o600
        and marker_info.st_size == 0
        and not _any_pg_running(base)
    ):
        shutil.rmtree(base)
        return True
    return False

"""Exercise the migration CLI against an isolated synthetic 0.37.0 root."""

import errno
import hashlib
import importlib.util
import io
import json
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import urllib.response
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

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


def _pg_test_temp_parent():
    """Use /tmp's canonical short path for Unix sockets on macOS and Linux."""
    try:
        path = Path("/tmp").resolve(strict=True)
    except OSError as exc:
        raise RuntimeError("/tmp is unavailable for DEV042 integration roots") from exc
    if path.is_dir() and os.access(path, os.W_OK | os.X_OK):
        return path
    raise RuntimeError("/tmp is not writable for DEV042 integration roots")


def test_pg_test_temp_parent_uses_canonical_tmp():
    assert _pg_test_temp_parent() == Path("/tmp").resolve(strict=True)


@pytest.fixture
def owned_e2e_area(pg_dsn, request):
    del pg_dsn  # Require the marked PG17 test harness before creating migration roots.
    parent_value = os.environ.get("PGTEST_E2E_PARENT")
    if not parent_value:
        pytest.fail("Run scripts/test_pg_queue.py to provision a marked DEV042 e2e parent")
    parent = Path(parent_value).resolve(strict=True)
    cluster_root = Path(os.environ["PGTEST_CLUSTER_ROOT"]).resolve(strict=True)
    parent_info = parent.lstat()
    parent_marker = parent / "DEV042_E2E_PARENT"
    marker_info = parent_marker.lstat()
    if (
        parent != cluster_root / "e2e"
        or parent_info.st_uid != os.getuid()
        or not stat.S_ISDIR(parent_info.st_mode)
        or parent_info.st_mode & 0o777 != 0o700
        or marker_info.st_uid != os.getuid()
        or not stat.S_ISREG(marker_info.st_mode)
        or marker_info.st_mode & 0o777 != 0o600
        or marker_info.st_size != 0
    ):
        pytest.fail("DEV042 e2e parent ownership is unverified")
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

    base = Path(tempfile.mkdtemp(prefix="e-", dir=parent))
    os.chmod(base, 0o700)
    marker = base / "DEV042_E2E_ROOTS"
    marker.touch(mode=0o600)
    request.node._vka_e2e_base = str(base)
    request.node._vka_e2e_cleanup = lambda: _cleanup_e2e_after_all_fixtures(base, marker)
    source = base / "source"
    source_tree = base / "source-037"
    service_shutdown = {}
    try:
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
        # On snapshot mismatch, emit only allowlisted counts and field labels.
        cli_entry = base / "local-cli.py"
        cli_entry.write_text(
            "import hashlib, importlib.util, json, os, sys\n"
            "from pathlib import Path\n"
            "import vka_core.embedding_eval as embedding_eval\n"
            "import vka_core.migration_snapshot as migration_snapshot\n"
            "embedding_eval.ASSETS_SHA256 = hashlib.sha256(\n"
            f"    Path({str(assets)!r}).read_bytes()\n"
            ").hexdigest()\n"
            "_compare_migration_snapshots = migration_snapshot.compare_migration_snapshots\n"
            "def _compare_with_safe_catalog_summary(\n"
            "    source, target, *, max_differences=100\n"
            "):\n"
            "    result = _compare_migration_snapshots(\n"
            "        source, target, max_differences=max_differences\n"
            "    )\n"
            "    if result['status'] != 'exact_match':\n"
            "        try:\n"
            "            names = (\n"
            "                'schema', 'table', 'column_ordinal', 'column_name', 'format_type',\n"
            "                'not_null', 'identity', 'generated', 'default_expression',\n"
            "                'collation_schema', 'collation_name', 'storage', 'compression',\n"
            "                'statistics_target', 'options', 'fdw_options',\n"
            "            )\n"
            "            before = source['catalog']['sections']['columns']\n"
            "            after = target['catalog']['sections']['columns']\n"
            "            before_by_key = {tuple(row[:4]): row for row in before}\n"
            "            after_by_key = {tuple(row[:4]): row for row in after}\n"
            "            def canonical_bytes(value):\n"
            "                return json.dumps(\n"
            "                    value, ensure_ascii=False, sort_keys=True,\n"
            "                    separators=(',', ':'), allow_nan=False,\n"
            "                ).encode('utf-8')\n"
            "            field_counts = {}\n"
            "            different_columns = 0\n"
            "            row_presence_differences = 0\n"
            "            for key in sorted(\n"
            "                before_by_key.keys() | after_by_key.keys(),\n"
            "                key=lambda item: json.dumps(\n"
            "                    item, ensure_ascii=False\n"
            "                ).encode('utf-8'),\n"
            "            ):\n"
            "                old, new = before_by_key.get(key), after_by_key.get(key)\n"
            "                if old is None or new is None:\n"
            "                    different_columns += 1\n"
            "                    row_presence_differences += 1\n"
            "                    continue\n"
            "                width = max(len(old or ()), len(new or ()))\n"
            "                fields = set()\n"
            "                for index in range(width):\n"
            "                    old_present = index < len(old)\n"
            "                    new_present = index < len(new)\n"
            "                    old_payload = (\n"
            "                        canonical_bytes(old[index]) if old_present else b'<absent>'\n"
            "                    )\n"
            "                    new_payload = (\n"
            "                        canonical_bytes(new[index]) if new_present else b'<absent>'\n"
            "                    )\n"
            "                    if old_payload != new_payload:\n"
            "                        fields.add(\n"
            "                            names[index] if index < len(names) else str(index)\n"
            "                        )\n"
            "                if fields:\n"
            "                    different_columns += 1\n"
            "                    for label in fields:\n"
            "                        field_counts[label] = field_counts.get(label, 0) + 1\n"
            "            summary = {\n"
            "                'source_column_rows': len(before),\n"
            "                'target_column_rows': len(after),\n"
            "                'different_columns': different_columns,\n"
            "                'row_presence_differences': row_presence_differences,\n"
            "                'field_counts': dict(sorted(field_counts.items())),\n"
            "            }\n"
            "            print(\n"
            "                'migration catalog diff summary: '\n"
            "                + json.dumps(summary, sort_keys=True),\n"
            "                file=sys.stderr,\n"
            "                flush=True,\n"
            "            )\n"
            "        except (IndexError, OSError, ValueError):\n"
            "            pass\n"
            "    return result\n"
            "migration_snapshot.compare_migration_snapshots = (\n"
            "    _compare_with_safe_catalog_summary\n"
            ")\n"
            "spec = importlib.util.spec_from_file_location(\n"
            f"    'local_mvp_e2e_cli', {str(LOCAL_SCRIPT)!r}\n"
            ")\n"
            "local = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(local)\n"
            "raise SystemExit(local.main(sys.argv[1:]))\n"
        )
        cli_entry.chmod(0o600)
        source_api_port = _available_tcp_port()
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
            "service_shutdown": service_shutdown,
        }
    finally:
        call_report = getattr(request.node, "rep_call", None)
        preserve_failed_case = call_report is None or call_report.failed
        _teardown_owned_e2e_area(
            base,
            marker,
            source,
            pg_bin,
            service_shutdown,
            preserve=preserve_failed_case,
        )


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


def test_local_backup_restore_cli_preserves_knowledge_proposal(owned_e2e_area):
    import importlib.util

    import psycopg
    from vka_core.import_jobs import documents_from_bytes
    from vka_core.knowledge import KnowledgeProposalRepository
    from vka_core.privacy import PrivacyRepository

    area = owned_e2e_area
    global CLI_ENTRY
    CLI_ENTRY = area["base"] / "backup-restore-cli.py"
    CLI_ENTRY.write_text(
        "import hashlib, importlib.util, sys\n"
        "from pathlib import Path\n"
        "import vka_core.embedding_eval as embedding_eval\n"
        "from vka_core.model_assets import load_manifest, verify_assets\n"
        f"assets = Path({str(area['assets'])!r})\n"
        "embedding_eval.ASSETS_SHA256 = hashlib.sha256(assets.read_bytes()).hexdigest()\n"
        f"spec = importlib.util.spec_from_file_location('local_mvp_cli', {str(LOCAL_SCRIPT)!r})\n"
        "local = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(local)\n"
        "original_validate_inputs = local.validate_inputs\n"
        "def validate_inputs(config, *, model=True):\n"
        "    original_validate_inputs(config, model=False)\n"
        "    if model:\n"
        "        verify_assets(Path(config['model_root']), load_manifest(Path(config['assets'])))\n"
        "local.validate_inputs = validate_inputs\n"
        "raise SystemExit(local.main(sys.argv[1:]))\n"
    )
    CLI_ENTRY.chmod(0o600)
    source = area["base"] / "target-backup-source"
    backup = area["base"] / "backup-output"
    restored = area["base"] / "target-backup-restored"

    initialized = _cli(
        "init",
        "--root",
        source,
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
    )
    assert initialized["status"] == "initialized_stopped"

    spec = importlib.util.spec_from_file_location("local_mvp_backup_restore", LOCAL_SCRIPT)
    local = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(local)
    dsn = local.dsn(source)
    with local.database(local.config(source)):
        privacy = PrivacyRepository(dsn)
        privacy.create_topic("local", "topic", "Synthetic backup topic")
        documents = documents_from_bytes(
            [
                {
                    "source_id": "synthetic-source",
                    "raw": "Synthetic content\n【关系：甲｜属于｜乙】".encode(),
                }
            ]
        )
        privacy.submit("local", "topic", documents, "synthetic-seed")
        task = privacy.claim_import("backup-worker")
        assert task is not None
        privacy.publish(task["id"], task["lease_token"], [[1.0] + [0.0] * 1023])
        proposal_repo = KnowledgeProposalRepository(dsn)
        assert proposal_repo.import_current_relations("local", "topic")["created_count"] == 1
        before = proposal_repo.list_proposals("local", "topic")["proposals"]
        with psycopg.connect(dsn) as conn:
            conn.execute(
                "INSERT INTO vka_billing.accounts "
                "(owner_id,version,monthly_limit_microusd,frozen) "
                "VALUES ('local',1,100000,false)"
            )
            conn.execute(
                "INSERT INTO vka_billing.grants "
                "(owner_id,topic_id,version,active,spec,expires_at) "
                "VALUES ('local','topic',1,true,'{\"kind\":\"synthetic\"}'::jsonb,"
                "'2099-01-01T00:00:00Z'::timestamptz)"
            )
    assert len(before) == 1
    assert before[0]["quote"] == "【关系：甲｜属于｜乙】"

    saved = _cli("backup", "--root", source, "--output", backup)
    assert saved["status"] == "backed_up_stopped"
    manifest = json.loads((backup / "manifest.json").read_text())
    assert manifest["inventory"]["vka_chat.knowledge_proposals"]["rows"] == 1

    restored_result = _cli("restore", "--backup", backup, "--root", restored)
    assert restored_result["status"] == "restored_stopped_hold"
    config = json.loads((restored / "local.json").read_text())
    assert config["restore_hold"] is True
    refusal = _assert_cli_rejected("run", "--root", restored)
    assert refusal["code"] == "restored_stack_requires_review_only"

    attestations = (
        "--acknowledge-current-source",
        "--acknowledge-costs-reviewed",
        "--acknowledge-deletions-reviewed",
        "--acknowledge-recovery-point",
        "--acknowledge-original-retained",
        "--acknowledge-unresolved-not-replayed",
    )
    review = _cli(
        "restore-review",
        "--source-root",
        source,
        "--root",
        restored,
        "--confirm-source-root",
        source,
        "--confirm-target-root",
        restored,
        *attestations,
    )
    assert review["status"] == "restore_activation_review_ready"
    assert review["equal_projection"] is True
    assert review["restore_hold"] is True
    review_report = json.loads(Path(review["report"]).read_text())
    assert review_report["phase"] == "prepared"
    assert Path(review["report"]).stat().st_mode & 0o777 == 0o600

    # Model a CLI hard exit after launching the held target's postmaster. The
    # next activation must verify and stop this idle owned cluster before retry.
    local.pg(
        local.config(restored),
        "-l",
        str(restored / "postgres.log"),
        "-w",
        "start",
    )

    activated = _cli(
        "restore-activate",
        "--root",
        restored,
        "--confirm-source-root",
        source,
        "--confirm-target-root",
        restored,
        "--expected-approval-sha256",
        review["approval_sha256"],
    )
    assert activated["status"] == "restore_activated_billing_frozen"
    assert activated["provider_authorization_granted"] is False
    assert activated["restore_hold"] is False
    assert activated["source_restore_hold"] is True

    source_config = json.loads((source / "local.json").read_text())
    restored_config = json.loads((restored / "local.json").read_text())
    assert source_config["restore_hold"] is True
    assert restored_config["restore_hold"] is False
    current_report = json.loads((restored / "restore-activation.json").read_text())
    assert current_report["phase"] == "activated"

    with local.database(local.config(restored)):
        with psycopg.connect(local.dsn(restored)) as conn:
            assert conn.execute(
                "SELECT version,monthly_limit_microusd,frozen "
                "FROM vka_billing.accounts WHERE owner_id='local'"
            ).fetchone() == (2, 100000, True)
            assert conn.execute(
                "SELECT version,active,spent,reserved FROM vka_billing.grants "
                "WHERE owner_id='local' AND topic_id='topic'"
            ).fetchone() == (2, False, 0, 0)

    spec = importlib.util.spec_from_file_location("local_mvp_verify_restored", LOCAL_SCRIPT)
    local = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(local)
    with local.database(local.config(restored)):
        after = KnowledgeProposalRepository(local.dsn(restored)).list_proposals("local", "topic")[
            "proposals"
        ]
    assert after == before
    assert not _any_pg_running(area["base"])


def test_migration_cli_abort_and_activation_resume_after_process_crash(prepared_migration):
    from vka_core import local_run_state, migration_receipt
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
    chat_crash_script = _chat_migration_report_crash_script(
        area["base"] / "crash-chat-report.py"
    )
    chat_crash = _run(
        [
            sys.executable,
            str(chat_crash_script),
            "migrate-chat",
            "--root",
            str(first),
            "--expected-receipt-sha256",
            digest,
        ],
        cwd=REPO,
        timeout=180,
    )
    assert chat_crash.returncode == 86
    chat_intent_path = first / "migration-chat-intent.json"
    chat_intent = json.loads(chat_intent_path.read_text())
    assert chat_intent["status"] == "prepared"
    assert not (first / "migration-chat-audit.json").exists()

    local_spec = importlib.util.spec_from_file_location(
        "local_mvp_chat_retry", LOCAL_SCRIPT
    )
    local = importlib.util.module_from_spec(local_spec)
    local_spec.loader.exec_module(local)
    target_config = local.read_json(first / "local.json")
    with local._migration_root_database(
        first,
        target_config,
        receipt["target_system_id"],
        final_admission=None,
    ) as (conn, _initial_admission):
        conn.execute(
            "INSERT INTO vka_chat.owner_context(owner_id,revision) VALUES (%s,0)",
            ("retry-drift",),
        )
        conn.commit()
    drifted_retry = _run(
        [
            sys.executable,
            str(CLI_ENTRY),
            "migrate-chat",
            "--root",
            str(first),
            "--expected-receipt-sha256",
            digest,
        ],
        cwd=REPO,
        timeout=180,
    )
    assert drifted_retry.returncode == 2
    assert _stderr_json(drifted_retry.stderr)["code"] == "migration_chat_data_changed"
    with local._migration_root_database(
        first,
        target_config,
        receipt["target_system_id"],
        final_admission=None,
    ) as (conn, _initial_admission):
        conn.execute("DELETE FROM vka_chat.owner_context WHERE owner_id=%s", ("retry-drift",))
        conn.commit()

    chat_migrated = _cli(
        "migrate-chat", "--root", first, "--expected-receipt-sha256", digest
    )
    assert chat_migrated["status"] == "migration_chat_verified"
    chat_report = json.loads((first / "migration-chat-audit.json").read_text())
    assert chat_report["format"] == "vka-chat-migration-audit-v2"
    assert chat_report["baseline_intent_sha256"] == hashlib.sha256(
        chat_intent_path.read_bytes()
    ).hexdigest()
    assert chat_report["preservation"]["before"] == chat_intent["baseline_data_projection"]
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
    _cli("migrate-chat", "--root", missing_model, "--expected-receipt-sha256", digest)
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
    _cli("migrate-chat", "--root", second, "--expected-receipt-sha256", digest)
    _cli(
        "migrate-activation-report", "--root", second, "--expected-receipt-sha256", digest
    )
    # Reconstruct a genuine legacy activation_pending root: both the activation
    # report and chat audit predate the v2 chat-proof binding, but their exact
    # bytes are about to be bound into receipt v4 by migrate-chat.
    legacy_chat_report = json.loads((second / "migration-chat-audit.json").read_text())
    legacy_chat_report["format"] = "vka-chat-migration-audit-v1"
    legacy_chat_report.pop("baseline_intent_sha256")
    local._write_private_bytes(
        second / "migration-chat-audit.json",
        local._migration_canonical_bytes(legacy_chat_report),
    )
    legacy_activation_report = json.loads(
        (second / "migration-activation-report.json").read_text()
    )
    legacy_activation_report["format"] = "vka-migration-activation-report-v1"
    legacy_activation_report.pop("chat_migration_report_sha256")
    report_sha = local._migration_json_sha256(legacy_activation_report)
    local._write_private_bytes(
        second / "migration-activation-report.json",
        local._migration_canonical_bytes(legacy_activation_report),
    )
    pending_legacy = dict(
        receipt,
        format=2,
        phase="activation_pending",
        activation_report_sha256=report_sha,
        activation_intents={
            step: None for step in migration_receipt._ACTIVATION_STEPS
        },
    )
    digest = local._write_migration_receipt_and_config(second, pending_legacy, digest)
    pending_report_path = second / "migration-chat-audit.json"
    pending_report_raw = pending_report_path.read_bytes()
    tampered_pending_report = json.loads(pending_report_raw)
    tampered_pending_report["source_admission_marker_sha256"] = "f" * 64
    local._write_private_bytes(
        pending_report_path,
        local._migration_canonical_bytes(tampered_pending_report),
    )
    rejected_pending_marker = _run(
        [
            sys.executable,
            str(CLI_ENTRY),
            "migrate-chat",
            "--root",
            str(second),
            "--expected-receipt-sha256",
            digest,
        ],
        cwd=REPO,
    )
    assert rejected_pending_marker.returncode == 2
    assert _stderr_json(rejected_pending_marker.stderr)["code"] == (
        "migration_chat_report_invalid"
    )
    assert read_receipt(second)[1] == digest
    local._write_private_bytes(pending_report_path, pending_report_raw)
    pending_config = local.read_json(second / "local.json")
    with local._migration_root_database(
        second,
        pending_config,
        receipt["target_system_id"],
        final_admission=None,
    ) as (conn, _initial_admission):
        conn.execute(
            "INSERT INTO vka_chat.owner_context(owner_id,revision) VALUES (%s,0)",
            ("pending-chat-drift",),
        )
        conn.commit()
    rejected_pending_drift = _run(
        [
            sys.executable,
            str(CLI_ENTRY),
            "migrate-chat",
            "--root",
            str(second),
            "--expected-receipt-sha256",
            digest,
        ],
        cwd=REPO,
    )
    assert rejected_pending_drift.returncode == 2
    assert _stderr_json(rejected_pending_drift.stderr)["code"] == (
        "migration_chat_state_changed"
    )
    still_pending, still_pending_sha = read_receipt(second)
    assert still_pending["phase"] == "activation_pending"
    assert still_pending_sha == digest
    with local._migration_root_database(
        second,
        pending_config,
        receipt["target_system_id"],
        final_admission=None,
    ) as (conn, _initial_admission):
        conn.execute(
            "DELETE FROM vka_chat.owner_context WHERE owner_id=%s",
            ("pending-chat-drift",),
        )
        conn.commit()
    bind_crash_script = _migration_receipt_sync_crash_script(
        area["base"] / "crash-chat-proof-config-sync.py", second
    )
    bind_crash = _run(
        [
            sys.executable,
            str(bind_crash_script),
            "migrate-chat",
            "--root",
            str(second),
            "--expected-receipt-sha256",
            digest,
        ],
        cwd=REPO,
    )
    assert bind_crash.returncode == 86
    journal_receipt, journal_sha = read_receipt(second)
    assert journal_receipt["format"] == 4
    journal_path = second / "migration-state-update.json"
    journal_raw = journal_path.read_bytes()
    journal_receipt_raw = (second / "migration-state.json").read_bytes()
    journal_config_raw = (second / "local.json").read_bytes()
    assert local.read_json(second / "local.json")[local.MIGRATION_CONFIG_KEY] == digest

    source_marker_path = source / "migration-admission.json"
    source_marker_raw = source_marker_path.read_bytes()
    source_marker = json.loads(source_marker_raw)
    local._write_private_bytes(
        source_marker_path,
        local._migration_canonical_bytes(dict(source_marker, state="closing")),
    )
    for command in (
        [
            "migrate-chat",
            "--root",
            str(second),
            "--expected-receipt-sha256",
            journal_sha,
        ],
        [
            "migrate-activate",
            "--root",
            str(second),
            "--expected-receipt-sha256",
            journal_sha,
            "--expected-report-sha256",
            report_sha,
            "--confirm-target-root",
            str(second),
        ],
    ):
        rejected = _run([sys.executable, str(CLI_ENTRY), *command], cwd=REPO)
        assert rejected.returncode == 2
        assert _stderr_json(rejected.stderr)["code"] == (
            "migration_admission_recovery_required"
        )
        assert (second / "migration-state.json").read_bytes() == journal_receipt_raw
        assert (second / "local.json").read_bytes() == journal_config_raw
        assert journal_path.read_bytes() == journal_raw
    local._write_private_bytes(source_marker_path, source_marker_raw)

    activation_path = second / "migration-activation-report.json"
    activation_raw = activation_path.read_bytes()
    changed_activation = json.loads(activation_raw)
    changed_activation["generated_at"] = "2099-01-01T00:00:00+00:00"
    changed_activation_raw = local._migration_canonical_bytes(changed_activation)
    changed_activation_sha = hashlib.sha256(changed_activation_raw).hexdigest()
    local._write_private_bytes(activation_path, changed_activation_raw)
    for command in (
        [
            "migrate-chat",
            "--root",
            str(second),
            "--expected-receipt-sha256",
            journal_sha,
        ],
        [
            "migrate-activate",
            "--root",
            str(second),
            "--expected-receipt-sha256",
            journal_sha,
            "--expected-report-sha256",
            changed_activation_sha,
            "--confirm-target-root",
            str(second),
        ],
    ):
        rejected = _run([sys.executable, str(CLI_ENTRY), *command], cwd=REPO)
        assert rejected.returncode == 2
        assert _stderr_json(rejected.stderr)["code"] == (
            "migration_activation_report_mismatch"
        )
        assert (second / "migration-state.json").read_bytes() == journal_receipt_raw
        assert (second / "local.json").read_bytes() == journal_config_raw
        assert journal_path.read_bytes() == journal_raw
    local._write_private_bytes(activation_path, activation_raw)

    # A bound legacy chat proof must be validated before either recovery
    # command consumes the receipt/config synchronization journal.
    chat_report_path = second / "migration-chat-audit.json"
    chat_report_raw = chat_report_path.read_bytes()
    tampered_chat_report = json.loads(chat_report_raw)
    tampered_chat_report["verified_receipt_sha256"] = "f" * 64
    tampered_chat_report_raw = local._migration_canonical_bytes(tampered_chat_report)
    for corrupt_report in (tampered_chat_report_raw, None):
        if corrupt_report is None:
            chat_report_path.unlink()
        else:
            local._write_private_bytes(chat_report_path, corrupt_report)
        for command in (
            [
                "migrate-chat",
                "--root",
                str(second),
                "--expected-receipt-sha256",
                journal_sha,
            ],
            [
                "migrate-activate",
                "--root",
                str(second),
                "--expected-receipt-sha256",
                journal_sha,
                "--expected-report-sha256",
                report_sha,
                "--confirm-target-root",
                str(second),
            ],
        ):
            rejected = _run([sys.executable, str(CLI_ENTRY), *command], cwd=REPO)
            assert rejected.returncode == 2
            assert (second / "migration-state.json").read_bytes() == journal_receipt_raw
            assert (second / "local.json").read_bytes() == journal_config_raw
            assert journal_path.read_bytes() == journal_raw
    local._write_private_bytes(chat_report_path, chat_report_raw)

    legacy_upgrade = _cli(
        "migrate-chat", "--root", second, "--expected-receipt-sha256", journal_sha
    )
    receipt, digest = read_receipt(second)
    assert legacy_upgrade["status"] == "chat_migration_already_verified"
    assert receipt["format"] == 4
    assert receipt["phase"] == "activation_pending"
    assert receipt["legacy_chat_migration_report_sha256"] == hashlib.sha256(
        (second / "migration-chat-audit.json").read_bytes()
    ).hexdigest()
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
    crash = _activation_crash_script(
        area["base"] / "crash-activation.py",
        area["assets"],
        step="source_restore_hold_set",
    )
    crashed = _run([sys.executable, str(crash), *args], cwd=REPO, timeout=180)
    assert crashed.returncode == 86

    pending, pending_sha = read_receipt(second)
    source_after_crash = (source / "local.json").read_bytes()
    assert pending["phase"] == "activation_pending"
    assert pending["activation_steps"]["source_restore_hold_set"] is False
    assert json.loads(source_after_crash)["restore_hold"] is True
    assert json.loads((second / "local.json").read_text())["restore_hold"] is True
    pending, pending_sha = _downgrade_receipt_v3_to_v2(second, local)
    assert pending["format"] == 2
    source_hold_recovery = _cli(
        "migrate-chat", "--root", second, "--expected-receipt-sha256", pending_sha
    )
    pending, pending_sha = read_receipt(second)
    assert source_hold_recovery["status"] == "chat_migration_already_verified"
    assert pending["format"] == 4
    assert pending["activation_steps"]["source_restore_hold_set"] is False
    assert _assert_cli_rejected(
        "run", "--root", second, "--migration-receipt-sha256", pending_sha
    )["code"] == "migration_root_not_activated"

    # A resumed activation must recheck the live closed marker before it can
    # freeze billing, disable grants, clear target hold, or open target admission.
    source_marker_path = source / "migration-admission.json"
    source_marker_raw = source_marker_path.read_bytes()
    source_marker = json.loads(source_marker_raw)
    assert source_marker["state"] == "closed"
    source_config_raw = (source / "local.json").read_bytes()
    target_config_raw = (second / "local.json").read_bytes()
    receipt_raw = (second / "migration-state.json").read_bytes()
    target_config_for_snapshot = local.read_json(second / "local.json")
    with local._migration_root_database(
        second,
        target_config_for_snapshot,
        pending["target_system_id"],
        final_admission=None,
    ) as (conn, admission_before):
        billing_before = local._migration_billing_projection(conn)
    changed_source_marker = dict(source_marker, state="closing")
    local._write_private_bytes(
        source_marker_path,
        local._migration_canonical_bytes(changed_source_marker),
    )
    rejected_marker_resume = _run(
        [
            sys.executable,
            str(CLI_ENTRY),
            "migrate-activate",
            "--root",
            str(second),
            "--expected-receipt-sha256",
            pending_sha,
            "--expected-report-sha256",
            report_sha,
            "--confirm-target-root",
            str(second),
        ],
        cwd=REPO,
    )
    assert rejected_marker_resume.returncode == 2
    assert _stderr_json(rejected_marker_resume.stderr)["code"] == (
        "migration_admission_recovery_required"
    )
    assert (second / "migration-state.json").read_bytes() == receipt_raw
    assert (source / "local.json").read_bytes() == source_config_raw
    assert (second / "local.json").read_bytes() == target_config_raw
    local._write_private_bytes(source_marker_path, source_marker_raw)
    with local._migration_root_database(
        second,
        target_config_for_snapshot,
        pending["target_system_id"],
        final_admission=None,
    ) as (conn, admission_after):
        assert local._migration_billing_projection(conn) == billing_before
    assert admission_after == admission_before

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

    target_hold_crash_script = _activation_fault_script(
        area["base"] / "crash-target-hold-clear-effect-after.py",
        assets=area["assets"],
        source=source,
        target=second,
        step="target_restore_hold_cleared",
        boundary="effect_after",
    )
    target_hold_crash = _run(
        [
            sys.executable,
            str(target_hold_crash_script),
            "migrate-activate",
            "--root",
            str(second),
            "--expected-receipt-sha256",
            pending_sha,
            "--expected-report-sha256",
            report_sha,
            "--confirm-target-root",
            str(second),
        ],
        cwd=REPO,
        timeout=180,
    )
    assert target_hold_crash.returncode == 86
    pending_after_target_hold, target_hold_sha = read_receipt(second)
    assert pending_after_target_hold["phase"] == "activation_pending"
    assert pending_after_target_hold["activation_steps"]["target_restore_hold_cleared"] is False
    assert json.loads((second / "local.json").read_text())["restore_hold"] is False
    target_spec = {
        "root": str(second),
        "pgdata": str(second / "pgdata"),
        "socket_dir": str(second / "socket"),
        "pg_bin": str(area["pg_bin"]),
        "system_id": pending_after_target_hold["target_system_id"],
    }
    assert local._migration_pg_running(target_spec)

    pending_after_target_hold, target_hold_sha = _downgrade_receipt_v3_to_v2(
        second, local
    )
    assert pending_after_target_hold["format"] == 2
    target_hold_recovery = _cli(
        "migrate-chat",
        "--root",
        second,
        "--expected-receipt-sha256",
        target_hold_sha,
    )
    recovered_target_hold, recovered_target_sha = read_receipt(second)
    assert target_hold_recovery["status"] == "chat_migration_already_verified"
    assert recovered_target_hold["format"] == 4
    assert recovered_target_hold["activation_steps"]["target_restore_hold_cleared"] is True
    with local._migration_root_database(
        second,
        local.read_json(second / "local.json"),
        recovered_target_hold["target_system_id"],
        final_admission=None,
    ) as (_conn, admission_after_recovery):
        assert admission_after_recovery is True

    repeated_chat = _cli(
        "migrate-chat",
        "--root",
        second,
        "--expected-receipt-sha256",
        recovered_target_sha,
    )
    assert repeated_chat["status"] == "chat_migration_already_verified"
    still_open, still_open_sha = read_receipt(second)
    assert still_open_sha == recovered_target_sha
    with local._migration_root_database(
        second,
        local.read_json(second / "local.json"),
        still_open["target_system_id"],
        final_admission=None,
    ) as (_conn, admission_after_repeat):
        assert admission_after_repeat is True

    resumed = _cli(
        "migrate-activate",
        "--root",
        second,
        "--expected-receipt-sha256",
        recovered_target_sha,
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


    activated, current_receipt_sha = read_receipt(second)
    assert activated["service_started_at"] is None

    # Ordinary chat writes after activation must not make the immutable
    # migration-time data projection look corrupt on an idempotent recheck.
    target_config = local.read_json(second / "local.json")
    with local._migration_root_database(
        second,
        target_config,
        activated["target_system_id"],
        final_admission=None,
    ) as (conn, _initial_admission):
        assert conn.execute(
            "SELECT version,monthly_limit_microusd,frozen "
            "FROM vka_billing.accounts WHERE owner_id='synthetic-owner'"
        ).fetchone() == (8, 100000, True)
        assert conn.execute(
            "SELECT version,active FROM vka_billing.grants "
            "WHERE owner_id='synthetic-owner' AND topic_id='synthetic-topic'"
        ).fetchone() == (12, False)
        conn.execute(
            "INSERT INTO vka_chat.owner_context(owner_id,revision) VALUES (%s,0)",
            ("post-activation-chat",),
        )
        conn.commit()
    already_active = _cli(
        "migrate-activate",
        "--root",
        second,
        "--expected-receipt-sha256",
        current_receipt_sha,
        "--expected-report-sha256",
        report_sha,
        "--confirm-target-root",
        second,
    )
    assert already_active["status"] == "already_activated"

    # Recreate the format-2 activated root used before chat proof binding. Its
    # migration-time audit remains immutable while normal post-activation chat
    # writes have advanced the live data projection. migrate-chat must bind the
    # historic audit-v2 proof after checking its schema, without rejecting
    # those writes. Restore its durable intent digest to match the v2 contract.
    legacy_chat_report_path = second / "migration-chat-audit.json"
    legacy_chat_report = json.loads(legacy_chat_report_path.read_text())
    legacy_chat_report["format"] = "vka-chat-migration-audit-v2"
    legacy_chat_report["baseline_intent_sha256"] = hashlib.sha256(
        (second / "migration-chat-intent.json").read_bytes()
    ).hexdigest()
    local._write_private_bytes(
        legacy_chat_report_path,
        local._migration_canonical_bytes(legacy_chat_report),
    )
    legacy_activated = dict(activated, format=2)
    legacy_activated.pop("legacy_chat_migration_report_sha256")
    legacy_activated.pop("legacy_chat_migration_verified_receipt_sha256")
    legacy_receipt_raw = migration_receipt.canonical_bytes(legacy_activated)
    migration_receipt.validate_receipt(legacy_activated)
    current_receipt_sha = hashlib.sha256(legacy_receipt_raw).hexdigest()
    local._write_private_bytes(second / "migration-state.json", legacy_receipt_raw)
    legacy_config = local.read_json(second / "local.json")
    legacy_config[local.MIGRATION_CONFIG_KEY] = current_receipt_sha
    local._write_private_bytes(
        second / "local.json", local._migration_canonical_bytes(legacy_config)
    )
    legacy_receipt, verified_legacy_sha = read_receipt(second)
    assert legacy_receipt["format"] == 2
    assert legacy_receipt["phase"] == "activated"
    assert verified_legacy_sha == current_receipt_sha

    legacy_chat_report_raw = legacy_chat_report_path.read_bytes()
    tampered_legacy_chat_report = json.loads(legacy_chat_report_raw)
    tampered_legacy_chat_report["source_admission_marker_sha256"] = "f" * 64
    local._write_private_bytes(
        legacy_chat_report_path,
        local._migration_canonical_bytes(tampered_legacy_chat_report),
    )
    rejected_legacy_marker = _run(
        [
            sys.executable,
            str(CLI_ENTRY),
            "migrate-chat",
            "--root",
            str(second),
            "--expected-receipt-sha256",
            current_receipt_sha,
        ],
        cwd=REPO,
    )
    assert rejected_legacy_marker.returncode == 2
    assert _stderr_json(rejected_legacy_marker.stderr)["code"] == (
        "migration_chat_report_invalid"
    )
    assert read_receipt(second)[1] == current_receipt_sha
    local._write_private_bytes(legacy_chat_report_path, legacy_chat_report_raw)

    # Independently exercise the audit-v2 report-to-intent marker comparison:
    # keep the report/current marker equal, alter only the durable intent, and
    # rebind the report to that altered intent digest.
    legacy_intent_path = second / "migration-chat-intent.json"
    legacy_intent_raw = legacy_intent_path.read_bytes()
    changed_intent = json.loads(legacy_intent_raw)
    changed_intent["source_admission_marker_sha256"] = "e" * 64
    changed_intent_raw = local._migration_canonical_bytes(changed_intent)
    changed_report = json.loads(legacy_chat_report_raw)
    changed_report["baseline_intent_sha256"] = hashlib.sha256(
        changed_intent_raw
    ).hexdigest()
    local._write_private_bytes(legacy_intent_path, changed_intent_raw)
    local._write_private_bytes(
        legacy_chat_report_path,
        local._migration_canonical_bytes(changed_report),
    )
    rejected_intent_marker = _run(
        [
            sys.executable,
            str(CLI_ENTRY),
            "migrate-chat",
            "--root",
            str(second),
            "--expected-receipt-sha256",
            current_receipt_sha,
        ],
        cwd=REPO,
    )
    assert rejected_intent_marker.returncode == 2
    assert _stderr_json(rejected_intent_marker.stderr)["code"] == (
        "migration_chat_report_invalid"
    )
    assert read_receipt(second)[1] == current_receipt_sha
    local._write_private_bytes(legacy_intent_path, legacy_intent_raw)
    local._write_private_bytes(legacy_chat_report_path, legacy_chat_report_raw)

    legacy_upgrade = _cli(
        "migrate-chat",
        "--root",
        second,
        "--expected-receipt-sha256",
        current_receipt_sha,
    )
    upgraded, current_receipt_sha = read_receipt(second)
    assert legacy_upgrade["status"] == "chat_migration_already_verified"
    assert upgraded["format"] == 4
    assert upgraded["phase"] == "activated"
    assert json.loads(legacy_chat_report_path.read_text())["format"] == (
        "vka-chat-migration-audit-v2"
    )
    assert upgraded["legacy_chat_migration_report_sha256"] == hashlib.sha256(
        legacy_chat_report_path.read_bytes()
    ).hexdigest()

    def resume_synthetic_account_while_running(root):
        resume_input = area["base"] / "account-resume.json"
        resume_output = area["base"] / "account-resume-receipt.json"
        _write_private_json(
            resume_input,
            {
                "expected_owner_version": 8,
                "monthly_limit_microusd": 100000,
                "confirmation": "RESUME_BILLING:synthetic-owner:8:100000",
            },
        )
        env = _clean_env()
        env["VKA_DATABASE_URL"] = (
            f"host={root / 'socket'} port=5432 user=vka_local dbname=postgres connect_timeout=3"
        )
        result = _run(
            [
                sys.executable,
                "-m",
                "vka_core.billing_cli",
                "account-resume",
                "--owner-id",
                "synthetic-owner",
                "--input",
                resume_input,
                "--output",
                resume_output,
            ],
            cwd=REPO,
            timeout=60,
            env=env,
        )
        assert result.returncode == 0, result.stderr
        resume_receipt = json.loads(resume_output.read_text())
        assert resume_receipt == {
            "owner_id": "synthetic-owner",
            "previous_owner_version": 8,
            "owner_version": 9,
            "monthly_limit_microusd": 100000,
            "resumed": True,
        }
        import psycopg

        with psycopg.connect(env["VKA_DATABASE_URL"]) as conn:
            assert conn.execute(
                "SELECT version,frozen,monthly_limit_microusd "
                "FROM vka_billing.accounts WHERE owner_id='synthetic-owner'"
            ).fetchone() == (9, False, 100000)
            assert conn.execute(
                "SELECT version,active FROM vka_billing.grants "
                "WHERE owner_id='synthetic-owner' AND topic_id='synthetic-topic'"
            ).fetchone() == (12, False)

    first_run_id = _run_migrated_target(
        area,
        second,
        current_receipt_sha,
        label="migrated-first-run",
        while_ready=resume_synthetic_account_while_running,
    )
    first_run, _ = local_run_state.read_run(second, first_run_id)
    assert first_run["state"] == "stopped"
    assert all(process["state"] == "stopped" for process in first_run["processes"].values())
    started, current_receipt_sha = read_receipt(second)
    assert started["service_started_at"] is not None

    second_run_id = _run_migrated_target(
        area, second, current_receipt_sha, label="migrated-second-run"
    )
    second_run, _ = local_run_state.read_run(second, second_run_id)
    assert second_run["state"] == "stopped"
    assert all(process["state"] == "stopped" for process in second_run["processes"].values())
    restarted, restarted_sha = read_receipt(second)
    assert restarted_sha == current_receipt_sha
    assert restarted["service_started_at"] == started["service_started_at"]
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
    base = tmp_path / "e-unknown-status"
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


def test_cleanup_preserves_failed_case_root_for_diagnostics(tmp_path):
    base = tmp_path / "e-failed-case"
    base.mkdir(mode=0o700)
    marker = base / "DEV042_E2E_ROOTS"
    marker.touch(mode=0o600)

    _teardown_owned_e2e_area(
        base,
        marker,
        base / "source",
        Path("/owned/postgres/bin"),
        {},
        preserve=True,
    )

    assert base.is_dir()
    assert marker.is_file()


@pytest.mark.parametrize(
    ("shutdown", "diagnostic"),
    [
        ("clean", None),
        ("timeout", "timed out"),
        ("identity_mismatch", "api PID exit unverified (mismatch)"),
        ("group_residue", "Process group 4243 remains"),
        ("socket_residue", "cache.sock"),
        ("missing_run", "Expected exactly one new service run"),
    ],
)
def test_migrated_run_cleans_up_after_injected_failure_without_using_proxy(
    monkeypatch, tmp_path, shutdown, diagnostic
):
    from vka_core import local_process_probe, local_run_state

    root = tmp_path / "target-run"
    old_run = root / "runs/old-run"
    old_run.mkdir(parents=True)
    run_dir = root / "runs/new-run"
    marker = tmp_path / "DEV042_E2E_ROOTS"
    marker.touch()
    port = _available_tcp_port()
    _write_private_json(root / "local.json", {"api_port": port})
    (root / "api-token").write_text("synthetic-token\n")
    redis_socket = root / "redis/cache.sock"
    if shutdown == "socket_residue":
        redis_socket.parent.mkdir()
        redis_socket.symlink_to(root / "absent")

    launcher = Mock(spec=subprocess.Popen)
    launcher.pid = 4242
    launcher.poll.return_value = None
    launcher.wait.return_value = 0
    if shutdown == "timeout":
        launcher.wait.side_effect = subprocess.TimeoutExpired("synthetic run", 90)

    def launch(*args, **kwargs):
        assert kwargs["start_new_session"] is True
        if shutdown != "missing_run":
            run_dir.mkdir()
            _write_private_json(
                run_dir / "service-endpoints.json",
                {
                    "root": str(root),
                    "run_id": run_dir.name,
                    "api_host": "127.0.0.1",
                    "api_port": port,
                    "pgdata": str(root / "pgdata"),
                    "pg_socket": str(root / "socket/.s.PGSQL.5432"),
                    "redis_socket": str(redis_socket),
                },
            )
        return launcher

    def read_run(run_root, run_id):
        launcher.wait.assert_called_once_with(timeout=90)
        assert (run_root, run_id) == (root, run_dir.name)
        return {
            "state": "stopped",
            "endpoint_context_sha256": _sha256(run_dir / "service-endpoints.json"),
            "processes": {"api": {"pid": 4243, "pgid": 4243}},
        }, None

    monkeypatch.setattr(subprocess, "Popen", launch)
    monkeypatch.setattr(local_run_state, "read_run", read_run)
    identity_status = Mock(return_value="mismatch" if shutdown == "identity_mismatch" else "absent")
    monkeypatch.setattr(local_process_probe, "identity_status", identity_status)
    group_exists = Mock(side_effect=lambda pgid: shutdown == "group_residue" and pgid == 4243)
    monkeypatch.setattr(local_process_probe, "process_group_exists", group_exists)
    census = Mock(return_value=[])
    monkeypatch.setattr(local_process_probe, "processes_for_run", census)
    pg_status = Mock(return_value=SimpleNamespace(returncode=3))
    monkeypatch.setattr(sys.modules[__name__], "_run", pg_status)

    monkeypatch.setattr(urllib.request, "getproxies", lambda: {"http": "http://127.0.0.1:1"})
    monkeypatch.setattr(urllib.request, "proxy_bypass", lambda host: False)
    requests = []

    def http_open(self, request):
        assert request.host == f"127.0.0.1:{port}"
        assert not request.has_proxy()
        auth = request.get_header("Authorization")
        requests.append((request.selector, auth))
        code = 401 if request.selector == "/v1/topics" and auth is None else 200
        response = urllib.response.addinfourl(io.BytesIO(), {}, request.full_url, code=code)
        response.msg = ""
        return response

    monkeypatch.setattr(urllib.request.HTTPHandler, "http_open", http_open)

    def fail_while_ready(ready_root):
        assert ready_root == root
        raise RuntimeError("injected after readiness and authentication")

    area = {"base": tmp_path, "pg_bin": tmp_path, "service_shutdown": {}}
    with pytest.raises(RuntimeError, match="injected after readiness") as injected:
        _run_migrated_target(area, root, "0" * 64, label="injected", while_ready=fail_while_ready)

    assert requests == [
        ("/health/ready", None),
        ("/v1/topics", None),
        ("/v1/topics", "Bearer synthetic-token"),
    ]
    launcher.send_signal.assert_called_once_with(signal.SIGTERM)
    launcher.wait.assert_called_once_with(timeout=90)
    launcher.kill.assert_not_called()
    assert area["service_shutdown"] == {root: diagnostic is None}
    stop_root = Mock()
    remove_area = Mock()
    monkeypatch.setattr(sys.modules[__name__], "_stop_owned_root", stop_root)
    monkeypatch.setattr(sys.modules[__name__], "_cleanup_owned_e2e_area", remove_area)
    if diagnostic is None:
        identity_status.assert_called_once_with({"pid": 4243, "pgid": 4243})
        assert [args.args for args in group_exists.call_args_list] == [(4242,), (4243,)]
        census.assert_called_once_with(run_dir, run_dir.name)
        pg_status.assert_called_once_with(
            [tmp_path / "pg_ctl", "-D", root / "pgdata", "status"], cwd=REPO, timeout=10
        )
        _teardown_owned_e2e_area(tmp_path, marker, old_run, tmp_path, area["service_shutdown"])
        stop_root.assert_called_once_with(old_run, tmp_path)
        remove_area.assert_not_called()
    else:
        assert any(diagnostic in note for note in injected.value.__notes__)
        with pytest.raises(pytest.fail.Exception, match="service shutdown is unverified"):
            _teardown_owned_e2e_area(tmp_path, marker, old_run, tmp_path, area["service_shutdown"])
        stop_root.assert_not_called()
        remove_area.assert_not_called()
        assert marker.is_file() and old_run.is_dir()


@pytest.mark.parametrize(
    ("outcomes", "cleanup_expected"),
    [
        pytest.param((True, True, True), True, id="all-phases-passed"),
        pytest.param((False, True, True), False, id="setup-failed"),
        pytest.param((True, False, True), False, id="call-failed"),
        pytest.param((True, True, False), False, id="teardown-failed"),
    ],
)
def test_e2e_cleanup_waits_for_final_teardown_report(outcomes, cleanup_expected):
    import conftest as integration_hooks

    nodeid = f"synthetic-e2e-cleanup-{id(outcomes)}"
    cleanup = Mock()
    item = SimpleNamespace(nodeid=nodeid, _vka_e2e_cleanup=cleanup)
    integration_hooks._remember_test_cleanup(item)
    for phase, passed in zip(("setup", "call", "teardown"), outcomes, strict=True):
        report = SimpleNamespace(nodeid=nodeid, when=phase, passed=passed)
        integration_hooks.pytest_runtest_logreport(report)
        if phase != "teardown":
            cleanup.assert_not_called()

    if cleanup_expected:
        cleanup.assert_called_once_with()
    else:
        cleanup.assert_not_called()
    assert nodeid not in integration_hooks._test_reports
    assert nodeid not in integration_hooks._test_cleanups


def test_e2e_cleanup_error_is_reported_without_aborting_pytest(monkeypatch):
    import conftest as integration_hooks

    monkeypatch.setattr(integration_hooks, "_test_cleanup_errors", {})
    nodeid = "synthetic-e2e-cleanup-error"
    cleanup = Mock(side_effect=RuntimeError("PostgreSQL status is unknown"))
    item = SimpleNamespace(
        nodeid=nodeid,
        _vka_e2e_base="/tmp/e-synthetic",
        _vka_e2e_cleanup=cleanup,
    )
    integration_hooks._remember_test_cleanup(item)
    for phase in ("setup", "call", "teardown"):
        integration_hooks.pytest_runtest_logreport(
            SimpleNamespace(nodeid=nodeid, when=phase, passed=True)
        )
    assert integration_hooks._test_cleanup_errors[nodeid] == (
        "path=/tmp/e-synthetic; reason=PostgreSQL status is unknown"
    )

    terminal = Mock()
    session = SimpleNamespace(
        exitstatus=pytest.ExitCode.OK,
        config=SimpleNamespace(
            pluginmanager=SimpleNamespace(
                getplugin=lambda name: terminal if name == "terminalreporter" else None
            )
        ),
    )
    integration_hooks.pytest_sessionfinish(session, pytest.ExitCode.OK)
    assert session.exitstatus == pytest.ExitCode.TESTS_FAILED
    terminal.write_sep.assert_called_once()
    diagnostic = terminal.write_sep.call_args.args[1]
    assert nodeid in diagnostic
    assert "/tmp/e-synthetic" in diagnostic
    assert nodeid not in integration_hooks._test_cleanup_errors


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
    _cli("migrate-chat", "--root", target, "--expected-receipt-sha256", digest)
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


@pytest.mark.parametrize("finish_activation_first", [False, True], ids=["pending", "activated"])
def test_legacy_activation_without_chat_report_recovers_after_target_open(
    prepared_migration, finish_activation_first
):
    from vka_core import migration_receipt
    from vka_core.migration_receipt import read_receipt

    area = prepared_migration
    source = area["source"]
    target = area["base"] / f"target-no-chat-report-{finish_activation_first}"
    local_spec = importlib.util.spec_from_file_location(
        "local_mvp_no_chat_report", LOCAL_SCRIPT
    )
    local = importlib.util.module_from_spec(local_spec)
    local_spec.loader.exec_module(local)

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
    _cli("migrate-chat", "--root", target, "--expected-receipt-sha256", digest)
    _cli("migrate-activation-report", "--root", target, "--expected-receipt-sha256", digest)

    activation_path = target / "migration-activation-report.json"
    activation_report = json.loads(activation_path.read_text())
    activation_report["format"] = "vka-migration-activation-report-v1"
    activation_report.pop("chat_migration_report_sha256")
    activation_report_sha = local._migration_json_sha256(activation_report)
    local._write_private_bytes(
        activation_path, local._migration_canonical_bytes(activation_report)
    )
    pending = dict(
        receipt,
        format=2,
        phase="activation_pending",
        activation_report_sha256=activation_report_sha,
        activation_intents={step: None for step in migration_receipt._ACTIVATION_STEPS},
    )
    digest = local._write_migration_receipt_and_config(target, pending, digest)
    _downgrade_chat_to_002(target, local, pending)
    for name in ("migration-chat-audit.json", "migration-chat-intent.json"):
        (target / name).unlink()

    # Model the historical migrator: it predated both the chat proof and the
    # current chat-state validator, while leaving the target at SQL 002.
    activation_crash_script = _activation_fault_script(
        area["base"] / f"crash-no-chat-report-{finish_activation_first}.py",
        assets=area["assets"],
        source=source,
        target=target,
        step="target_restore_hold_cleared",
        boundary="effect_after",
        bypass_chat_proof=True,
        bypass_chat_state_validation=True,
    )
    crashed = _run(
        [
            sys.executable,
            str(activation_crash_script),
            "migrate-activate",
            "--root",
            str(target),
            "--expected-receipt-sha256",
            digest,
            "--expected-report-sha256",
            activation_report_sha,
            "--confirm-target-root",
            str(target),
        ],
        cwd=REPO,
        timeout=180,
    )
    assert crashed.returncode == 86
    interrupted, interrupted_sha = read_receipt(target)
    assert interrupted["activation_steps"]["target_restore_hold_cleared"] is False
    assert json.loads((target / "local.json").read_text())["restore_hold"] is False
    target_spec = {
        "root": str(target),
        "pgdata": str(target / "pgdata"),
        "socket_dir": str(target / "socket"),
        "pg_bin": str(area["pg_bin"]),
        "system_id": interrupted["target_system_id"],
    }
    assert local._migration_pg_running(target_spec)

    # The existing template1 client must remain connected and PG must not be
    # stopped during takeover. PostgreSQL smart shutdown also rejects new
    # clients globally while waiting for the existing session to finish.
    import psycopg

    held_client = psycopg.connect(local._migration_maintenance_dsn(target))
    try:
        client_rejected = _run(
            [
                sys.executable,
                str(CLI_ENTRY),
                "migrate-chat",
                "--root",
                str(target),
                "--expected-receipt-sha256",
                interrupted_sha,
            ],
            cwd=REPO,
            timeout=180,
        )
        assert client_rejected.returncode == 2
        assert _stderr_json(client_rejected.stderr)["code"] == (
            "migration_database_clients_present"
        )
        assert local._migration_pg_running(target_spec)
        assert held_client.execute("SELECT 1").fetchone() == (1,)
        assert stat.S_IMODE((target / "socket").stat().st_mode) == 0o700
    finally:
        held_client.close()

    if finish_activation_first:
        finish_script = _activation_fault_script(
            area["base"] / "finish-no-chat-report-activation.py",
            assets=area["assets"],
            source=source,
            target=target,
            step="unused-step",
            boundary="unused-boundary",
            bypass_chat_proof=True,
            bypass_chat_state_validation=True,
        )
        finished = _run(
            [
                sys.executable,
                str(finish_script),
                "migrate-activate",
                "--root",
                str(target),
                "--expected-receipt-sha256",
                interrupted_sha,
                "--expected-report-sha256",
                activation_report_sha,
                "--confirm-target-root",
                str(target),
            ],
            cwd=REPO,
            timeout=180,
        )
        assert finished.returncode == 0, finished.stderr
        activated, interrupted_sha = read_receipt(target)
        assert activated["phase"] == "activated"
        assert not (target / "migration-chat-audit.json").exists()
        migrated = _cli(
            "migrate-chat", "--root", target, "--expected-receipt-sha256", interrupted_sha
        )
        assert migrated["status"] == "migration_chat_verified"
    else:
        mark_crash_script = _chat_migration_mark_crash_script(
            area["base"] / "crash-chat-proof-after-step-mark.py"
        )
        # The activation crash left PostgreSQL running and the legacy audit
        # files absent. migrate-chat must be able to take over this owned PG
        # process, recover the baseline, and resume the proof.
        mark_crash = _run(
            [
                sys.executable,
                str(mark_crash_script),
                "migrate-chat",
                "--root",
                str(target),
                "--expected-receipt-sha256",
                interrupted_sha,
            ],
            cwd=REPO,
            timeout=180,
        )
        assert mark_crash.returncode == 86
        marked, marked_sha = read_receipt(target)
        assert marked["activation_steps"]["target_restore_hold_cleared"] is True
        intent = json.loads((target / "migration-chat-intent.json").read_text())
        report = json.loads((target / "migration-chat-audit.json").read_text())
        assert report["verified_receipt_sha256"] == intent["verified_receipt_sha256"]
        assert report["verified_receipt_sha256"] != marked_sha
        migrated = _cli(
            "migrate-chat", "--root", target, "--expected-receipt-sha256", marked_sha
        )
        assert migrated["status"] == "chat_migration_already_verified"

    migrated_receipt, migrated_sha = read_receipt(target)
    assert migrated_receipt["format"] == 4
    if finish_activation_first:
        assert migrated_receipt["phase"] == "activated"
    else:
        assert migrated_receipt["phase"] == "activation_pending"
        repeated = _cli(
            "migrate-chat", "--root", target, "--expected-receipt-sha256", migrated_sha
        )
        assert repeated["status"] == "chat_migration_already_verified"
    migrated_receipt, migrated_sha = read_receipt(target)
    assert migrated_receipt["activation_steps"]["target_restore_hold_cleared"] is True
    with local._migration_root_database(
        target,
        local.read_json(target / "local.json"),
        migrated_receipt["target_system_id"],
        final_admission=None,
    ) as (_conn, admission):
        assert admission is True
    if not finish_activation_first:
        resumed = _cli(
            "migrate-activate",
            "--root",
            target,
            "--expected-receipt-sha256",
            migrated_sha,
            "--expected-report-sha256",
            activation_report_sha,
            "--confirm-target-root",
            target,
        )
        assert resumed["status"] == "activated"
    assert not _any_pg_running(area["base"])

    # A hard interruption can leave an activated target's DB admission closed.
    # A verified retry must recover that state and restore the expected open DB.
    target_spec = {
        "root": str(target),
        "pgdata": str(target / "pgdata"),
        "socket_dir": str(target / "socket"),
        "pg_bin": str(area["pg_bin"]),
        "system_id": migrated_receipt["target_system_id"],
    }
    local._migration_pg_control(
        target_spec,
        "-l",
        str(target / "postgres.log"),
        "-w",
        "start",
    )
    local._set_root_database_admission(target, False)
    migrated_receipt, migrated_sha = read_receipt(target)
    recovered_closed_admission = _cli(
        "migrate-chat", "--root", target, "--expected-receipt-sha256", migrated_sha
    )
    assert recovered_closed_admission["status"] == "chat_migration_already_verified"
    with local._migration_root_database(
        target,
        local.read_json(target / "local.json"),
        migrated_receipt["target_system_id"],
        final_admission=None,
    ) as (_conn, admission_after_recovery):
        assert admission_after_recovery is True
    assert not _any_pg_running(area["base"])


def test_running_migration_target_smart_stop_preserves_racing_client(prepared_migration):
    import threading

    import psycopg
    from vka_core.migration_receipt import read_receipt

    area = prepared_migration
    source = area["source"]
    target = area["base"] / "target-smart-stop-race"
    local_spec = importlib.util.spec_from_file_location("local_mvp_smart_stop_race", LOCAL_SCRIPT)
    local = importlib.util.module_from_spec(local_spec)
    local_spec.loader.exec_module(local)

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
    receipt, _digest = read_receipt(target)
    spec = {
        "root": str(target),
        "pgdata": str(target / "pgdata"),
        "socket_dir": str(target / "socket"),
        "pg_bin": str(area["pg_bin"]),
        "system_id": receipt["target_system_id"],
    }
    local._migration_pg_control(
        spec, "-l", str(target / "postgres.log"), "-w", "start"
    )

    dsn = local._migration_maintenance_dsn(target)

    def start_racing_client():
        client_connected = threading.Event()
        watch_shutdown = threading.Event()
        outcome = {}

        def racing_client():
            try:
                with psycopg.connect(dsn) as connection:
                    client_connected.set()
                    if not watch_shutdown.wait(10):
                        outcome["error"] = "smart stop was not requested"
                        return
                    deadline = time.monotonic() + 15
                    while time.monotonic() < deadline:
                        try:
                            with psycopg.connect(dsn, connect_timeout=1):
                                pass
                        except psycopg.Error:
                            outcome["new_connections_rejected"] = True
                            break
                        time.sleep(0.02)
                    outcome["existing_query_succeeded"] = (
                        connection.execute("SELECT 1").fetchone() == (1,)
                    )
            except Exception as exc:
                outcome["error"] = type(exc).__name__

        thread = threading.Thread(target=racing_client, daemon=True)
        thread.start()
        assert client_connected.wait(10), "racing PG client failed to connect"
        watch_shutdown.set()
        return thread, outcome

    race_outcomes = []
    original_control = local._migration_pg_control

    def observe_smart_stop(control_spec, *args, **kwargs):
        racing = None
        if "smart" in args and "stop" in args:
            racing = start_racing_client()
        try:
            return original_control(control_spec, *args, **kwargs)
        finally:
            if racing is not None:
                thread, outcome = racing
                thread.join(timeout=20)
                race_outcomes.append(outcome)
                if thread.is_alive():
                    outcome["error"] = "racing client did not finish"

    local._migration_pg_control = observe_smart_stop
    with local._migration_root_database(
        target,
        local.read_json(target / "local.json"),
        receipt["target_system_id"],
        final_admission=None,
    ) as (connection, _initial_admission):
        assert connection.execute("SELECT 1").fetchone() == (1,)

    assert len(race_outcomes) == 2, "entry and teardown must both use smart shutdown"
    assert race_outcomes == [
        {"new_connections_rejected": True, "existing_query_succeeded": True},
        {"new_connections_rejected": True, "existing_query_succeeded": True},
    ]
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


def _chat_migration_report_crash_script(path):
    body = "\n".join(
        [
            "import importlib.util, os, sys",
            "from pathlib import Path",
            f"path = {str(LOCAL_SCRIPT)!r}",
            "spec = importlib.util.spec_from_file_location('local_mvp_chat_crash', path)",
            "local = importlib.util.module_from_spec(spec)",
            "spec.loader.exec_module(local)",
            "write_private = local._write_private_bytes",
            "def crash_before_report(path, raw, **kwargs):",
            "    if Path(path).name == 'migration-chat-audit.json': os._exit(86)",
            "    return write_private(path, raw, **kwargs)",
            "local._write_private_bytes = crash_before_report",
            "raise SystemExit(local.main(sys.argv[1:]))",
        ]
    )
    path.write_text(body + "\n")
    path.chmod(0o600)
    return path


def _migration_receipt_sync_crash_script(path, target):
    body = "\n".join(
        [
            "import importlib.util, os, sys",
            "from pathlib import Path",
            f"target_root = Path({str(target)!r})",
            f"path = {str(LOCAL_SCRIPT)!r}",
            "spec = importlib.util.spec_from_file_location('local_mvp_receipt_sync_crash', path)",
            "local = importlib.util.module_from_spec(spec)",
            "spec.loader.exec_module(local)",
            "original = local._sync_migration_config_digest",
            "def crash_before_config_sync(root, *args, **kwargs):",
            "    if Path(root) == target_root: os._exit(86)",
            "    return original(root, *args, **kwargs)",
            "local._sync_migration_config_digest = crash_before_config_sync",
            "raise SystemExit(local.main(sys.argv[1:]))",
        ]
    )
    path.write_text(body + "\n")
    path.chmod(0o600)
    return path


def _downgrade_receipt_v3_to_v2(root, local):
    from vka_core import migration_receipt
    from vka_core.migration_receipt import read_receipt

    receipt, _digest = read_receipt(root)
    assert receipt["format"] in {3, 4}
    legacy = dict(receipt, format=2)
    legacy.pop("legacy_chat_migration_report_sha256")
    legacy.pop("legacy_chat_migration_verified_receipt_sha256", None)
    migration_receipt.validate_receipt(legacy)
    raw = migration_receipt.canonical_bytes(legacy)
    digest = hashlib.sha256(raw).hexdigest()
    local._write_private_bytes(Path(root) / "migration-state.json", raw)
    config = local.read_json(Path(root) / "local.json")
    config[local.MIGRATION_CONFIG_KEY] = digest
    local._write_private_bytes(
        Path(root) / "local.json", local._migration_canonical_bytes(config)
    )
    return read_receipt(root)


def _downgrade_chat_to_002(root, local, receipt):
    """Seed a private pre-003 target root for legacy activation compatibility."""
    old_sql = (REPO / "packages/core/vka_core/chat_sql/002_chat_events.sql").read_text(
        encoding="utf-8"
    )
    start = old_sql.index("CREATE FUNCTION vka_chat.capture_response_event()")
    end = old_sql.index("\n\nCREATE TRIGGER chat_response_events", start)
    old_function = old_sql[start:end].replace(
        "CREATE FUNCTION vka_chat.capture_response_event()",
        "CREATE OR REPLACE FUNCTION vka_chat.capture_response_event()",
    )
    with local._migration_root_database(
        root,
        local.read_json(Path(root) / "local.json"),
        receipt["target_system_id"],
        final_admission=None,
    ) as (conn, initial_admission):
        conn.execute("DROP TRIGGER chat_response_events_insert ON vka_chat.responses")
        conn.execute("DROP TRIGGER chat_response_events_update ON vka_chat.responses")
        conn.execute(old_function)
        conn.execute(
            "CREATE TRIGGER chat_response_events AFTER INSERT OR UPDATE OF state "
            "ON vka_chat.responses FOR EACH ROW "
            "EXECUTE FUNCTION vka_chat.capture_response_event()"
        )
        conn.execute(
            "DELETE FROM vka_chat.migrations "
            "WHERE version='003_chat_partial_answer_events.sql'"
        )
        conn.commit()
        assert initial_admission is False


def _activation_fault_script(
    path,
    *,
    assets,
    source,
    target,
    step,
    boundary,
    bypass_chat_proof=False,
    bypass_chat_state_validation=False,
):
    lines = [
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
    ]
    if bypass_chat_proof:
        lines.append(
            "local._activation_chat_migration_report = lambda root, receipt, report: None"
        )
    if bypass_chat_state_validation:
        lines.append(
            "local._chat_migration_state = lambda conn, *, include_data_projection=True: {}"
        )
    lines.append("raise SystemExit(local.main(sys.argv[1:]))")
    body = "\n".join(lines)
    path.write_text(body + "\n")
    path.chmod(0o600)
    return path


def _chat_migration_mark_crash_script(path):
    body = "\n".join(
        [
            "import importlib.util, os, sys",
            f"path = {str(LOCAL_SCRIPT)!r}",
            "spec = importlib.util.spec_from_file_location('local_mvp_chat_mark_crash', path)",
            "local = importlib.util.module_from_spec(spec)",
            "spec.loader.exec_module(local)",
            "original = local._mark_activation_step",
            "def mark_then_crash(root, receipt, digest, step, **kwargs):",
            "    result = original(root, receipt, digest, step, **kwargs)",
            "    if step == 'target_restore_hold_cleared': os._exit(86)",
            "    return result",
            "local._mark_activation_step = mark_then_crash",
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
    tool_paths = [
        str(Path(found).resolve().parent)
        for name in ("pg_ctl", "redis-server", "git")
        if (found := shutil.which(name))
    ]
    path = os.pathsep.join(dict.fromkeys((*tool_paths, "/usr/bin", "/bin")))
    return {"PATH": path, "LC_ALL": "C", "LANG": "C", "TZ": "UTC"}


def _run(argv, *, cwd, timeout=120, env=None):
    return subprocess.run(
        [str(item) for item in argv],
        cwd=cwd,
        env=env or _clean_env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
        check=False,
    )


class _RejectRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _run_migrated_target(area, root, receipt_sha256, *, label, while_ready=None):
    config = json.loads((root / "local.json").read_text())
    api_port = config["api_port"]
    endpoint = f"http://127.0.0.1:{api_port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _RejectRedirects())
    token = (root / "api-token").read_text().strip()
    runs = root / "runs"
    before = {path.name for path in runs.iterdir() if path.is_dir()}
    log_path = area["base"] / f"{label}.log"
    with log_path.open("wb") as log:
        area["service_shutdown"][root] = False
        process = subprocess.Popen(
            [
                sys.executable,
                str(CLI_ENTRY),
                "run",
                "--root",
                str(root),
                "--migration-receipt-sha256",
                receipt_sha256,
            ],
            cwd=REPO,
            env=_clean_env(),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    pytest.fail(
                        f"migrated run exited early ({process.returncode}): "
                        f"{log_path.read_text(errors='replace')}"
                    )
                try:
                    status_lines = log_path.read_text(errors="replace").splitlines()
                except OSError:
                    status_lines = []
                fully_serving = False
                for line in status_lines:
                    try:
                        status = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(status, dict) and status.get("status") == "serving":
                        fully_serving = True
                        break
                if not fully_serving:
                    time.sleep(0.2)
                    continue
                try:
                    with opener.open(endpoint + "/health/ready", timeout=1) as response:
                        if response.status == 200:
                            break
                except urllib.error.HTTPError as exc:
                    exc.close()
                except OSError:
                    pass
                time.sleep(0.2)
            else:
                pytest.fail(
                    f"migrated run did not become ready: {log_path.read_text(errors='replace')}"
                )

            unauthenticated = urllib.request.Request(endpoint + "/v1/topics")
            try:
                with opener.open(unauthenticated, timeout=3):
                    pytest.fail("migrated API accepted an unauthenticated topic request")
            except urllib.error.HTTPError as exc:
                with exc:
                    assert exc.code == 401
            authenticated = urllib.request.Request(
                endpoint + "/v1/topics", headers={"Authorization": f"Bearer {token}"}
            )
            with opener.open(authenticated, timeout=3) as response:
                assert response.status == 200

            if while_ready is not None:
                while_ready(root)
        finally:
            test_error = sys.exc_info()[1]
            try:
                if process.poll() is None:
                    process.send_signal(signal.SIGTERM)
                returncode = process.wait(timeout=90)
                run_id, state = _verify_migrated_run_exit(
                    root, before, api_port, area["pg_bin"], process.pid
                )
            except Exception as exc:
                message = f"Unverified migrated run shutdown for {root}. See {log_path}."
                if test_error is None:
                    raise AssertionError(message) from exc
                test_error.add_note(f"{message} {exc}")
            else:
                area["service_shutdown"][root] = True

    assert returncode == 0, log_path.read_text(errors="replace")
    assert state == "stopped"
    return run_id


def _verify_migrated_run_exit(root, before, api_port, pg_bin, launcher_pid):
    from vka_core import local_process_probe, local_run_state

    runs = root / "runs"
    after = {path.name for path in runs.iterdir() if path.is_dir()}
    created = after - before
    assert len(created) == 1, f"Expected exactly one new service run, found {sorted(created)}"
    run_id = created.pop()
    run_dir = runs / run_id
    manifest, _ = local_run_state.read_run(root, run_id)
    assert manifest["state"] in {"stopped", "failed"}, manifest["state"]

    pgdata = root / "pgdata"
    pg_socket = root / "socket/.s.PGSQL.5432"
    redis_socket = root / "redis/cache.sock"
    context_raw = (run_dir / "service-endpoints.json").read_bytes()
    assert hashlib.sha256(context_raw).hexdigest() == manifest.get("endpoint_context_sha256")
    context = json.loads(context_raw)
    expected = {
        "root": str(root),
        "run_id": run_id,
        "api_host": "127.0.0.1",
        "api_port": api_port,
        "pgdata": str(pgdata),
        "pg_socket": str(pg_socket),
        "redis_socket": str(redis_socket),
    }
    assert {key: context.get(key) for key in expected} == expected, "Run endpoints changed"

    groups = {launcher_pid}  # The direct child was launched in a new session.
    for role, record in manifest["processes"].items():
        if record["pid"] is not None:
            observed = local_process_probe.identity_status(record)
            assert observed == "absent", f"{role} PID exit unverified ({observed})"
        if record["pgid"] is not None:
            groups.add(record["pgid"])
    for pgid in sorted(groups):
        assert not local_process_probe.process_group_exists(pgid), f"Process group {pgid} remains"
    assert not local_process_probe.processes_for_run(run_dir, run_id), "Run process residue"

    status = _run([pg_bin / "pg_ctl", "-D", pgdata, "status"], cwd=REPO, timeout=10)
    assert status.returncode == 3, f"PostgreSQL shutdown unverified ({status.returncode})"
    for path in (
        pgdata / "postmaster.pid",
        pg_socket,
        pg_socket.with_name(pg_socket.name + ".lock"),
        redis_socket,
    ):
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        raise AssertionError(f"Service endpoint or PID file remains at {path}")

    address = ("127.0.0.1", api_port)
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(address)
    with socket.socket() as probe:
        probe.settimeout(0.25)
        assert probe.connect_ex(address) == errno.ECONNREFUSED, "API listener not proven absent"
    return run_id, manifest["state"]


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


def _teardown_owned_e2e_area(
    base, marker, source, pg_bin, service_shutdown, *, preserve=False
):
    unverified = [str(root) for root, verified in service_shutdown.items() if not verified]
    if unverified:
        pytest.fail(f"Preserving {base} because service shutdown is unverified for {unverified}")
    if source.exists():
        _stop_owned_root(source, pg_bin)
    for target in base.glob("target-*"):
        if target not in service_shutdown:
            _stop_owned_root(target, pg_bin)
    if preserve:
        print(f"Preserving failed DEV042 case for diagnostics: {base}", file=sys.stderr)


def _cleanup_e2e_after_all_fixtures(base, marker):
    if not _cleanup_owned_e2e_area(base, marker):
        raise RuntimeError(f"Preserving {base} because owned scratch-root cleanup was not verified")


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


def _cleanup_owned_e2e_area(base, marker, *, allowed_parent=None):
    base = Path(base)
    marker = Path(marker)
    if allowed_parent is None:
        allowed_parent = os.environ.get("PGTEST_E2E_PARENT") or _pg_test_temp_parent()
    allowed_parent = Path(allowed_parent).resolve(strict=True)
    try:
        info = base.lstat()
        marker_info = marker.lstat()
    except FileNotFoundError:
        return False
    if (
        base.parent == Path(allowed_parent)
        and base.name.startswith("e-")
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

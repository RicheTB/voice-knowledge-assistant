"""Synthetic pure-Python tests for DEV042 backup binding projections."""

import hashlib
import json
from datetime import UTC, datetime
from uuid import UUID

import pytest
from vka_core.migration_binding import (
    MigrationBindingError,
    build_privacy_manifests,
    build_source_removals,
    validate_backup_cleanup,
    validate_privacy_projection,
)

INSTANCE = "12345678-1234-4234-8234-123456789abc"
OWNER = "owner-a"
SCOPE = "scope-a"
VERSION = "a" * 64
SOURCE_BINDINGS = {
    "instance_id": INSTANCE,
    "source_system_id": "734920183746",
    "backup_manifest_sha256": "b" * 64,
    "backup_dump_sha256": "c" * 64,
}
PREP_SOURCE = {
    "root": "/synthetic/source-root",
    "device": 8,
    "inode": 42,
    "system_id": SOURCE_BINDINGS["source_system_id"],
    "local_config_sha256": "d" * 64,
}
PREP_BINDINGS = {
    "source": PREP_SOURCE,
    "profile_sha256": "e" * 64,
    "preflight_report_sha256": "f" * 64,
    "backup_manifest_sha256": SOURCE_BINDINGS["backup_manifest_sha256"],
    "backup_dump_sha256": SOURCE_BINDINGS["backup_dump_sha256"],
}


def source_row(source_id="source-a"):
    return {
        "owner_id": OWNER,
        "scope_id": SCOPE,
        "source_id": source_id,
        "version_sha256": VERSION,
        "task_id": None,
        "created_at_utc": None,
        "source_deleted": True,
        "current_version_sha256": VERSION,
        "task_kind": None,
        "task_state": None,
        "task_attempts": None,
        "task_deadline_at_utc": None,
        "import_job_exists": False,
        "import_job_owner_id": None,
        "import_job_scope_id": None,
        "import_job_error_code": None,
        "result_generation_id": None,
        "result_index_revision": None,
        "result_generation_owner_id": None,
        "result_generation_scope_id": None,
        "result_generation_profile_id": None,
        "result_generation_state": None,
        "result_generation_idempotency_key": None,
        "scope_live_source_count": 0,
        "scope_active_generation_id": None,
        "scope_active_generation_state": None,
        "scope_active_generation_built_data_revision": None,
        "scope_active_generation_profile_id": None,
        "scope_index_revision": 0,
        "scope_data_revision": 0,
    }


def successful_source_row():
    row = source_row()
    task_id = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    generation_id = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
    row.update(
        task_id=task_id,
        created_at_utc=datetime(2026, 11, 20, 12, 13, 14, 15000, tzinfo=UTC),
        task_kind="txt_import",
        task_state="succeeded",
        task_attempts=1,
        task_deadline_at_utc="2026-11-20T12:14:14.000000Z",
        import_job_exists=True,
        import_job_owner_id=OWNER,
        import_job_scope_id=SCOPE,
        # Existing 002_import_jobs.sql clears this field on successful jobs.
        import_job_error_code=None,
        result_generation_id=generation_id,
        result_index_revision=2,
        result_generation_owner_id=OWNER,
        result_generation_scope_id=SCOPE,
        result_generation_profile_id="bge-small-v1",
        result_generation_state="active",
        result_generation_idempotency_key=f"import:{task_id}",
        scope_live_source_count=1,
        scope_active_generation_id=generation_id,
        scope_active_generation_state="active",
        scope_active_generation_built_data_revision=4,
        scope_active_generation_profile_id="bge-small-v1",
        scope_index_revision=2,
        scope_data_revision=4,
    )
    return row


def purges():
    return [
        {
            "owner_id": "owner-z",
            "topic_id": "topic-z",
            "request_key": UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc"),
            "purged_at": "2026-11-20T12:00:00+00:00",
        },
        {
            "owner_id": "owner-a",
            "topic_id": "topic-a",
            "request_key": UUID("dddddddd-dddd-4ddd-8ddd-dddddddddddd"),
            "purged_at": "2026-11-20T12:01:00+00:00",
        },
    ]


def cleanup_for(manifests):
    topics = []
    for manifest in manifests:
        topics.append(
            {
                "owner_id": manifest["owner_id"],
                "topic_id": manifest["topic_id"],
                "request_key": manifest["key"],
                "privacy_manifest_sha256": manifest["manifest_sha256"],
                "copies": [],
                "operator_confirms_no_unlisted_copies": True,
            }
        )
    return {
        "format": "vka-backup-cleanup-v1",
        "instance_id": INSTANCE,
        "source_system_id": SOURCE_BINDINGS["source_system_id"],
        "backup_manifest_sha256": SOURCE_BINDINGS["backup_manifest_sha256"],
        "backup_dump_sha256": SOURCE_BINDINGS["backup_dump_sha256"],
        "topics": topics,
    }


def raw_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def canonical_json(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def privacy_prep_report(manifests):
    return {
        "format": "vka-privacy-cleanup-prep-v1",
        "status": "privacy_cleanup_prepared",
        "checked_at": "2026-11-20T12:30:00.123456+00:00",
        "source": PREP_SOURCE.copy(),
        "profile_sha256": PREP_BINDINGS["profile_sha256"],
        "preflight_report_sha256": PREP_BINDINGS["preflight_report_sha256"],
        "backup_manifest_sha256": PREP_BINDINGS["backup_manifest_sha256"],
        "backup_dump_sha256": PREP_BINDINGS["backup_dump_sha256"],
        "privacy_manifests": manifests,
        "privacy_projection_sha256": hashlib.sha256(canonical_json(manifests)).hexdigest(),
    }


def test_source_removals_have_exact_fields_canonical_sha_and_utf8_key_order():
    result = build_source_removals(
        [source_row("z-source"), source_row("a-source")], SOURCE_BINDINGS
    )

    assert list(result) == [
        "format",
        "instance_id",
        "source_system_id",
        "backup_manifest_sha256",
        "backup_dump_sha256",
        "rows",
        "projection_sha256",
    ]
    assert result["format"] == "vka-source-removals-v1"
    assert len(result["rows"][0]) == 30
    assert list(result["rows"][0]) == [
        "owner_id",
        "scope_id",
        "source_id",
        "version_sha256",
        "task_id",
        "created_at_utc",
        "source_deleted",
        "current_version_sha256",
        "task_kind",
        "task_state",
        "task_attempts",
        "task_deadline_at_utc",
        "import_job_exists",
        "import_job_owner_id",
        "import_job_scope_id",
        "import_job_error_code",
        "result_generation_id",
        "result_index_revision",
        "result_generation_owner_id",
        "result_generation_scope_id",
        "result_generation_profile_id",
        "result_generation_state",
        "result_generation_idempotency_key",
        "scope_live_source_count",
        "scope_active_generation_id",
        "scope_active_generation_state",
        "scope_active_generation_built_data_revision",
        "scope_active_generation_profile_id",
        "scope_index_revision",
        "scope_data_revision",
    ]
    assert [row["source_id"] for row in result["rows"]] == ["a-source", "z-source"]
    body = {key: value for key, value in result.items() if key != "projection_sha256"}
    expected_sha = hashlib.sha256(
        json.dumps(
            body,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()
    assert result["projection_sha256"] == expected_sha


def test_source_removals_accepts_success_job_with_null_error_code():
    result = build_source_removals([successful_source_row()], SOURCE_BINDINGS)

    assert result["rows"][0]["task_state"] == "succeeded"
    assert result["rows"][0]["import_job_error_code"] is None
    assert result["rows"][0]["created_at_utc"] == "2026-11-20T12:13:14.015000Z"


@pytest.mark.parametrize(
    ("mutate", "error"),
    [
        (lambda row: row.update(extra="no"), "source_removals_format"),
        (lambda row: row.update(scope_id=""), "source_removals_format"),
        (lambda row: row.update(version_sha256="A" * 64), "source_removals_format"),
        (lambda row: row.update(source_deleted=False), "source_removals_stale_version"),
        (lambda row: row.update(current_version_sha256="d" * 64), "source_removals_stale_version"),
        (lambda row: row.update(scope_data_revision=True), "source_removals_format"),
    ],
)
def test_source_removals_rejects_malformed_or_stale_rows(mutate, error):
    row = source_row()
    mutate(row)
    with pytest.raises(MigrationBindingError, match=error):
        build_source_removals([row], SOURCE_BINDINGS)


def test_source_removals_duplicate_task_and_current_generation_gates():
    with pytest.raises(MigrationBindingError, match="source_removals_duplicate"):
        build_source_removals([source_row(), source_row()], SOURCE_BINDINGS)

    queued = successful_source_row()
    queued["task_state"] = "queued"
    with pytest.raises(MigrationBindingError, match="source_removals_rebuild_required"):
        build_source_removals([queued], SOURCE_BINDINGS)

    stale_scope = successful_source_row()
    stale_scope["scope_active_generation_built_data_revision"] = 3
    with pytest.raises(MigrationBindingError, match="source_removals_rebuild_required"):
        build_source_removals([stale_scope], SOURCE_BINDINGS)


def test_source_removals_rejects_missing_job_and_binding_mismatch():
    missing_job = successful_source_row()
    missing_job["import_job_exists"] = False
    with pytest.raises(MigrationBindingError, match="source_removals_rebuild_required"):
        build_source_removals([missing_job], SOURCE_BINDINGS)

    wrong_owner = successful_source_row()
    wrong_owner["import_job_owner_id"] = "other-owner"
    with pytest.raises(MigrationBindingError, match="source_removals_binding_mismatch"):
        build_source_removals([wrong_owner], SOURCE_BINDINGS)


def test_source_removals_limit_and_hash_bindings_are_enforced():
    with pytest.raises(MigrationBindingError, match="source_removals_limit"):
        build_source_removals([source_row()] * 10_001, SOURCE_BINDINGS)
    bad_binding = SOURCE_BINDINGS | {"backup_dump_sha256": "not-a-sha"}
    with pytest.raises(MigrationBindingError, match="source_removals_hash_mismatch"):
        build_source_removals([], bad_binding)


def test_privacy_manifests_match_repository_shape_hash_and_stable_sort():
    manifests = build_privacy_manifests(INSTANCE, purges())

    assert [(item["owner_id"], item["topic_id"]) for item in manifests] == [
        ("owner-a", "topic-a"),
        ("owner-z", "topic-z"),
    ]
    manifest = manifests[0]
    assert set(manifest) == {
        "schema_version",
        "instance_id",
        "owner_id",
        "topic_id",
        "key",
        "purged_at",
        "manifest_sha256",
    }
    body = {key: value for key, value in manifest.items() if key != "manifest_sha256"}
    assert (
        manifest["manifest_sha256"]
        == hashlib.sha256(
            json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
    )


def test_privacy_manifests_reject_duplicate_purge_keys_and_malformed_rows():
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_binding_mismatch"):
        build_privacy_manifests(INSTANCE, purges()[:1] * 2)
    bad = purges()[:1]
    bad[0]["unexpected"] = "field"
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_format"):
        build_privacy_manifests(INSTANCE, bad)


def test_validate_privacy_projection_returns_raw_and_manifest_projection_sha():
    manifests = build_privacy_manifests(INSTANCE, purges())
    report = privacy_prep_report(manifests)
    raw = raw_json(report)

    result = validate_privacy_projection(raw, manifests, PREP_BINDINGS)

    assert result == {
        "prep_report": report,
        "prep_report_bytes_sha256": hashlib.sha256(raw).hexdigest(),
        "privacy_projection_sha256": hashlib.sha256(canonical_json(manifests)).hexdigest(),
    }


def test_validate_privacy_projection_enforces_raw_json_guards_and_size():
    manifests = build_privacy_manifests(INSTANCE, [])
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_missing"):
        validate_privacy_projection(None, manifests, PREP_BINDINGS)
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_format"):
        validate_privacy_projection(b"\xff", manifests, PREP_BINDINGS)
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_format"):
        validate_privacy_projection(b'{"status":"x","status":"y"}', manifests, PREP_BINDINGS)
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_format"):
        validate_privacy_projection(b'{"checked_at":1.5}', manifests, PREP_BINDINGS)
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_limit"):
        validate_privacy_projection(b" " * (2 * 1024 * 1024 + 1), manifests, PREP_BINDINGS)


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("status", "not-prepared", "privacy_cleanup_format"),
        ("checked_at", "2026-11-20T12:30:00.123456+08:00", "privacy_cleanup_format"),
        ("profile_sha256", "bad", "privacy_cleanup_format"),
        ("privacy_projection_sha256", "0" * 64, "privacy_cleanup_format"),
    ],
)
def test_validate_privacy_projection_rejects_invalid_status_time_and_hashes(field, value, error):
    manifests = build_privacy_manifests(INSTANCE, purges())
    report = privacy_prep_report(manifests)
    report[field] = value

    with pytest.raises(MigrationBindingError, match=error):
        validate_privacy_projection(raw_json(report), manifests, PREP_BINDINGS)


def test_validate_privacy_projection_checks_exact_schema_bindings_and_snapshot():
    manifests = build_privacy_manifests(INSTANCE, purges())
    report = privacy_prep_report(manifests)
    report["unexpected"] = True
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_format"):
        validate_privacy_projection(raw_json(report), manifests, PREP_BINDINGS)

    report = privacy_prep_report(manifests)
    report["source"]["inode"] += 1
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_binding_mismatch"):
        validate_privacy_projection(raw_json(report), manifests, PREP_BINDINGS)

    report = privacy_prep_report(manifests)
    report["preflight_report_sha256"] = "1" * 64
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_binding_mismatch"):
        validate_privacy_projection(raw_json(report), manifests, PREP_BINDINGS)

    report = privacy_prep_report(manifests)
    report["privacy_manifests"] = []
    report["privacy_projection_sha256"] = hashlib.sha256(canonical_json([])).hexdigest()
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_binding_mismatch"):
        validate_privacy_projection(raw_json(report), manifests, PREP_BINDINGS)


def test_cleanup_returns_raw_and_canonical_sha_and_counts():
    manifests = build_privacy_manifests(INSTANCE, purges())
    cleanup = cleanup_for(manifests)
    raw = raw_json(cleanup)

    result = validate_backup_cleanup(raw, manifests, SOURCE_BINDINGS)

    assert result["cleanup"] == cleanup
    assert result["cleanup_bytes_sha256"] == hashlib.sha256(raw).hexdigest()
    assert result["cleanup_canonical_sha256"] == hashlib.sha256(canonical_json(cleanup)).hexdigest()
    assert result["topic_count"] == 2
    assert result["copy_count"] == 0


def test_cleanup_rejects_raw_bytes_duplicate_keys_floats_and_oversize():
    manifests = build_privacy_manifests(INSTANCE, [])
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_missing"):
        validate_backup_cleanup(None, manifests, SOURCE_BINDINGS)
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_format"):
        validate_backup_cleanup(b"\xff", manifests, SOURCE_BINDINGS)
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_format"):
        validate_backup_cleanup(b'{"format":"x","format":"y"}', manifests, SOURCE_BINDINGS)
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_format"):
        validate_backup_cleanup(b'{"number":1.0}', manifests, SOURCE_BINDINGS)
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_limit"):
        validate_backup_cleanup(b" " * (16 * 1024 * 1024 + 1), manifests, SOURCE_BINDINGS)


def test_privacy_manifest_and_cleanup_array_count_limits():
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_limit"):
        build_privacy_manifests(INSTANCE, purges()[:1] * 10_001)

    too_many_topics = cleanup_for([])
    topic = {
        "owner_id": OWNER,
        "topic_id": SCOPE,
        "request_key": "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
        "privacy_manifest_sha256": "d" * 64,
        "copies": [],
        "operator_confirms_no_unlisted_copies": True,
    }
    too_many_topics["topics"] = [topic] * 10_001
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_limit"):
        validate_backup_cleanup(raw_json(too_many_topics), [], SOURCE_BINDINGS)

    manifests = build_privacy_manifests(INSTANCE, purges()[:1])
    too_many_copies = cleanup_for(manifests)
    too_many_copies["topics"][0]["copies"] = [
        {
            "copy_id": f"copy-{index:05d}",
            "location_label": "archive",
            "backup_manifest_sha256": "d" * 64,
            "backup_dump_sha256": "e" * 64,
            "disposition": "deleted",
            "cleanup_receipt_sha256": "f" * 64,
        }
        for index in range(10_001)
    ]
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_limit"):
        validate_backup_cleanup(raw_json(too_many_copies), manifests, SOURCE_BINDINGS)


def test_cleanup_requires_exact_schema_bindings_and_topic_bijection():
    manifests = build_privacy_manifests(INSTANCE, purges())
    cleanup = cleanup_for(manifests)
    cleanup["extra"] = "no"
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_format"):
        validate_backup_cleanup(raw_json(cleanup), manifests, SOURCE_BINDINGS)

    cleanup = cleanup_for(manifests)
    cleanup["backup_dump_sha256"] = "e" * 64
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_binding_mismatch"):
        validate_backup_cleanup(raw_json(cleanup), manifests, SOURCE_BINDINGS)

    cleanup = cleanup_for(manifests)
    cleanup["topics"].pop()
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_binding_mismatch"):
        validate_backup_cleanup(raw_json(cleanup), manifests, SOURCE_BINDINGS)


def test_cleanup_rejects_array_order_confirmation_and_copy_failures():
    manifests = build_privacy_manifests(INSTANCE, purges())
    cleanup = cleanup_for(manifests)
    cleanup["topics"].reverse()
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_format"):
        validate_backup_cleanup(raw_json(cleanup), manifests, SOURCE_BINDINGS)

    cleanup = cleanup_for(manifests)
    cleanup["topics"][0]["operator_confirms_no_unlisted_copies"] = False
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_unlisted_copies"):
        validate_backup_cleanup(raw_json(cleanup), manifests, SOURCE_BINDINGS)

    cleanup = cleanup_for(manifests)
    cleanup["topics"][0]["copies"] = [
        {
            "copy_id": "copy-1",
            "location_label": "cold archive",
            "backup_manifest_sha256": "d" * 64,
            "backup_dump_sha256": "e" * 64,
            "disposition": "retained",
            "cleanup_receipt_sha256": "f" * 64,
        }
    ]
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_not_deleted"):
        validate_backup_cleanup(raw_json(cleanup), manifests, SOURCE_BINDINGS)


def test_cleanup_requires_copy_receipt_and_rejects_current_backup_as_history():
    manifests = build_privacy_manifests(INSTANCE, purges()[:1])
    cleanup = cleanup_for(manifests)
    topic = cleanup["topics"][0]
    topic["copies"] = [
        {
            "copy_id": "archive:1",
            "location_label": "Local archive",
            "backup_manifest_sha256": SOURCE_BINDINGS["backup_manifest_sha256"],
            "backup_dump_sha256": SOURCE_BINDINGS["backup_dump_sha256"],
            "disposition": "deleted",
            "cleanup_receipt_sha256": "f" * 64,
        }
    ]
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_binding_mismatch"):
        validate_backup_cleanup(raw_json(cleanup), manifests, SOURCE_BINDINGS)

    topic["copies"][0]["backup_manifest_sha256"] = "d" * 64
    topic["copies"][0]["backup_dump_sha256"] = "e" * 64
    topic["copies"][0]["cleanup_receipt_sha256"] = None
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_not_deleted"):
        validate_backup_cleanup(raw_json(cleanup), manifests, SOURCE_BINDINGS)


def test_cleanup_copy_ids_are_globally_unique_and_copy_array_is_sorted():
    manifests = build_privacy_manifests(INSTANCE, purges())
    cleanup = cleanup_for(manifests)
    copy = {
        "copy_id": "copy-1",
        "location_label": "Archive A",
        "backup_manifest_sha256": "d" * 64,
        "backup_dump_sha256": "e" * 64,
        "disposition": "deleted",
        "cleanup_receipt_sha256": "f" * 64,
    }
    cleanup["topics"][0]["copies"] = [copy]
    cleanup["topics"][1]["copies"] = [copy.copy()]
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_duplicate_copy"):
        validate_backup_cleanup(raw_json(cleanup), manifests, SOURCE_BINDINGS)

    cleanup["topics"][1]["copies"] = []
    cleanup["topics"][0]["copies"] = [copy | {"copy_id": "z"}, copy | {"copy_id": "a"}]
    with pytest.raises(MigrationBindingError, match="privacy_cleanup_format"):
        validate_backup_cleanup(raw_json(cleanup), manifests, SOURCE_BINDINGS)

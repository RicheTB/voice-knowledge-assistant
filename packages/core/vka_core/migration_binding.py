"""Pure projection and validation helpers for DEV042 migration bindings."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from uuid import UUID

_MAX_ROWS = 10_000
_MAX_BYTES = 16 * 1024 * 1024
_MAX_PREP_REPORT_BYTES = 2 * 1024 * 1024
_MAX_COPIES = 10_000
_SHA_RE = re.compile(r"[0-9a-f]{64}\Z")
_SYSTEM_ID_RE = re.compile(r"[1-9][0-9]*\Z")
_ERROR_CODE_RE = re.compile(r"[A-Za-z0-9_]{1,128}\Z")
_COPY_ID_RE = re.compile(r"[A-Za-z0-9._:-]{1,128}\Z")
_UTC_TIME_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z\Z")

_SOURCE_BINDING_KEYS = frozenset(
    {
        "instance_id",
        "source_system_id",
        "backup_manifest_sha256",
        "backup_dump_sha256",
    }
)
_SOURCE_ROW_ORDER = (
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
)
_SOURCE_ROW_KEYS = frozenset(_SOURCE_ROW_ORDER)
_SOURCE_KEY_FIELDS = ("owner_id", "scope_id", "source_id", "version_sha256")
_UUID_FIELDS = (
    "task_id",
    "result_generation_id",
    "scope_active_generation_id",
)
_SHA_FIELDS = ("version_sha256", "current_version_sha256")
_TASK_KINDS = frozenset({"noop", "txt_import"})
_TASK_STATES = frozenset({"queued", "running", "succeeded", "cancelled", "failed"})
_GENERATION_STATES = frozenset({"ready", "active", "retired"})
_PURGE_KEYS = frozenset({"owner_id", "topic_id", "request_key", "purged_at"})
_PRIVACY_MANIFEST_KEYS = frozenset(
    {
        "schema_version",
        "instance_id",
        "owner_id",
        "topic_id",
        "key",
        "purged_at",
        "manifest_sha256",
    }
)
_PRIVACY_PREP_SOURCE_KEYS = frozenset(
    {"root", "device", "inode", "system_id", "local_config_sha256"}
)
_PRIVACY_PREP_BINDING_KEYS = frozenset(
    {
        "source",
        "profile_sha256",
        "preflight_report_sha256",
        "backup_manifest_sha256",
        "backup_dump_sha256",
    }
)
_PRIVACY_PREP_REPORT_KEYS = frozenset(
    {
        "format",
        "status",
        "checked_at",
        "source",
        "profile_sha256",
        "preflight_report_sha256",
        "backup_manifest_sha256",
        "backup_dump_sha256",
        "privacy_manifests",
        "privacy_projection_sha256",
    }
)
_CLEANUP_TOP_KEYS = frozenset(
    {
        "format",
        "instance_id",
        "source_system_id",
        "backup_manifest_sha256",
        "backup_dump_sha256",
        "topics",
    }
)
_CLEANUP_TOPIC_KEYS = frozenset(
    {
        "owner_id",
        "topic_id",
        "request_key",
        "privacy_manifest_sha256",
        "copies",
        "operator_confirms_no_unlisted_copies",
    }
)
_CLEANUP_COPY_KEYS = frozenset(
    {
        "copy_id",
        "location_label",
        "backup_manifest_sha256",
        "backup_dump_sha256",
        "disposition",
        "cleanup_receipt_sha256",
    }
)


class MigrationBindingError(ValueError):
    """A validation failure whose string value is a stable DEV042 error code."""


def _fail(code: str) -> None:
    raise MigrationBindingError(code)


def _exact_mapping(value: object, keys: frozenset[str], code: str) -> Mapping:
    if not isinstance(value, Mapping) or set(value) != keys:
        _fail(code)
    if any(type(key) is not str for key in value):
        _fail(code)
    return value


def _json_bytes(value: object, code: str) -> bytes:
    def reject_unsupported(item: object) -> None:
        if item is None or type(item) in {str, bool, int}:
            return
        if isinstance(item, list):
            for child in item:
                reject_unsupported(child)
            return
        if isinstance(item, dict):
            for key, child in item.items():
                if type(key) is not str:
                    _fail(code)
                reject_unsupported(child)
            return
        _fail(code)

    reject_unsupported(value)
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError):
        _fail(code)


def _canonical_sha256(value: object, code: str) -> str:
    return hashlib.sha256(_json_bytes(value, code)).hexdigest()


def _digest(value: object, code: str) -> str:
    if type(value) is not str or _SHA_RE.fullmatch(value) is None:
        _fail(code)
    return value


def _system_id(value: object, code: str) -> str:
    if type(value) is not str or _SYSTEM_ID_RE.fullmatch(value) is None:
        _fail(code)
    return value


def _identifier(value: object, code: str) -> str:
    if type(value) is not str or not value.strip() or "\0" in value:
        _fail(code)
    try:
        if len(value.encode("utf-8")) > 512:
            _fail(code)
    except UnicodeError:
        _fail(code)
    return value


def _uuid_text(value: object, code: str) -> str:
    if isinstance(value, UUID):
        return str(value)
    if type(value) is not str:
        _fail(code)
    try:
        parsed = UUID(value)
    except (ValueError, AttributeError, UnicodeError):
        _fail(code)
    if str(parsed) != value:
        _fail(code)
    return value


def _nullable_uuid(value: object, code: str) -> str | None:
    return None if value is None else _uuid_text(value, code)


def _nonnegative_integer(value: object, code: str) -> int:
    if type(value) is not int or value < 0:
        _fail(code)
    return value


def _utc_timestamp(value: object, code: str) -> str:
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            _fail(code)
        value = value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
    if type(value) is not str or _UTC_TIME_RE.fullmatch(value) is None:
        _fail(code)
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        _fail(code)
    if parsed.isoformat(timespec="microseconds").replace("+00:00", "Z") != value:
        _fail(code)
    return value


def _privacy_timestamp(value: object, code: str) -> str:
    if type(value) is not str:
        _fail(code)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        _fail(code)
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.isoformat() != value:
        _fail(code)
    return value


def _validate_source_bindings(bindings: object, code: str) -> dict[str, str]:
    value = _exact_mapping(bindings, _SOURCE_BINDING_KEYS, code)
    instance_id = _uuid_text(value["instance_id"], code)
    source_system_id = _system_id(value["source_system_id"], code)
    manifest_sha = _digest(value["backup_manifest_sha256"], code)
    dump_sha = _digest(value["backup_dump_sha256"], code)
    return {
        "instance_id": instance_id,
        "source_system_id": source_system_id,
        "backup_manifest_sha256": manifest_sha,
        "backup_dump_sha256": dump_sha,
    }


def _source_row(row: object) -> dict[str, object]:
    value = _exact_mapping(row, _SOURCE_ROW_KEYS, "source_removals_format")
    result = dict(value)
    for field in ("owner_id", "scope_id", "source_id"):
        result[field] = _identifier(value[field], "source_removals_format")
    for field in _SHA_FIELDS:
        result[field] = _digest(value[field], "source_removals_format")
    for field in _UUID_FIELDS:
        result[field] = _nullable_uuid(value[field], "source_removals_format")

    result["source_deleted"] = value["source_deleted"]
    if type(value["source_deleted"]) is not bool:
        _fail("source_removals_format")
    if not value["source_deleted"] or result["version_sha256"] != result["current_version_sha256"]:
        _fail("source_removals_stale_version")

    for field in ("created_at_utc", "task_deadline_at_utc"):
        item = value[field]
        result[field] = None if item is None else _utc_timestamp(item, "source_removals_format")

    task_kind = value["task_kind"]
    task_state = value["task_state"]
    if task_kind is not None and (type(task_kind) is not str or task_kind not in _TASK_KINDS):
        _fail("source_removals_format")
    if task_state is not None and (type(task_state) is not str or task_state not in _TASK_STATES):
        _fail("source_removals_format")
    result["task_attempts"] = (
        None
        if value["task_attempts"] is None
        else _nonnegative_integer(value["task_attempts"], "source_removals_format")
    )

    job_exists = value["import_job_exists"]
    if type(job_exists) is not bool:
        _fail("source_removals_format")
    result["import_job_exists"] = job_exists

    for field in ("import_job_owner_id", "import_job_scope_id"):
        item = value[field]
        result[field] = None if item is None else _identifier(item, "source_removals_format")
    error_code = value["import_job_error_code"]
    if error_code is not None and (
        type(error_code) is not str or _ERROR_CODE_RE.fullmatch(error_code) is None
    ):
        _fail("source_removals_format")

    result_revision = value["result_index_revision"]
    result["result_index_revision"] = (
        None
        if result_revision is None
        else _nonnegative_integer(result_revision, "source_removals_format")
    )
    for field in ("result_generation_owner_id", "result_generation_scope_id"):
        item = value[field]
        result[field] = None if item is None else _identifier(item, "source_removals_format")
    profile = value["result_generation_profile_id"]
    result["result_generation_profile_id"] = (
        None if profile is None else _identifier(profile, "source_removals_format")
    )
    generation_state = value["result_generation_state"]
    if generation_state is not None and (
        type(generation_state) is not str or generation_state not in _GENERATION_STATES
    ):
        _fail("source_removals_format")
    idempotency_key = value["result_generation_idempotency_key"]
    if idempotency_key is not None:
        if type(idempotency_key) is not str or "\0" in idempotency_key:
            _fail("source_removals_format")
        try:
            if len(idempotency_key.encode("utf-8")) > 512:
                _fail("source_removals_format")
        except UnicodeError:
            _fail("source_removals_format")

    result["scope_live_source_count"] = _nonnegative_integer(
        value["scope_live_source_count"], "source_removals_format"
    )
    active_profile = value["scope_active_generation_profile_id"]
    result["scope_active_generation_profile_id"] = (
        None if active_profile is None else _identifier(active_profile, "source_removals_format")
    )
    active_state = value["scope_active_generation_state"]
    if active_state is not None and (
        type(active_state) is not str or active_state not in _GENERATION_STATES
    ):
        _fail("source_removals_format")
    result["scope_active_generation_state"] = active_state
    for field in (
        "scope_active_generation_built_data_revision",
        "scope_index_revision",
        "scope_data_revision",
    ):
        item = value[field]
        result[field] = (
            None if item is None else _nonnegative_integer(item, "source_removals_format")
        )

    _validate_task_bindings(result, error_code)
    _validate_scope_generation(result)
    return {field: result[field] for field in _SOURCE_ROW_ORDER}


def _validate_task_bindings(row: dict[str, object], error_code: object) -> None:
    task_id = row["task_id"]
    job_exists = row["import_job_exists"]
    job_fields = (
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
    )
    task_fields = (
        "created_at_utc",
        "task_kind",
        "task_state",
        "task_attempts",
        "task_deadline_at_utc",
    )
    if task_id is None:
        if any(row[field] is not None for field in task_fields) or job_exists:
            _fail("source_removals_binding_mismatch")
        if any(row[field] is not None for field in job_fields):
            _fail("source_removals_binding_mismatch")
        return

    if any(row[field] is None for field in task_fields):
        _fail("source_removals_binding_mismatch")
    if not job_exists:
        _fail("source_removals_rebuild_required")
    if row["task_kind"] != "txt_import" or row["task_state"] in {"queued", "running"}:
        _fail("source_removals_rebuild_required")

    owner_id = row["owner_id"]
    scope_id = row["scope_id"]
    if row["import_job_owner_id"] != owner_id or row["import_job_scope_id"] != scope_id:
        _fail("source_removals_binding_mismatch")

    generation_id = row["result_generation_id"]
    if generation_id is None:
        if row["task_state"] == "succeeded":
            _fail("source_removals_rebuild_required")
        if any(row[field] is not None for field in job_fields[4:]):
            _fail("source_removals_binding_mismatch")
        return

    if row["result_index_revision"] is None:
        _fail("source_removals_binding_mismatch")
    if (
        row["result_generation_owner_id"] != owner_id
        or row["result_generation_scope_id"] != scope_id
    ):
        _fail("source_removals_binding_mismatch")
    if row["result_generation_profile_id"] is None or row["result_generation_state"] is None:
        _fail("source_removals_binding_mismatch")
    if row["result_generation_idempotency_key"] != f"import:{task_id}":
        _fail("source_removals_rebuild_required")


def _validate_scope_generation(row: dict[str, object]) -> None:
    active_id = row["scope_active_generation_id"]
    active_state = row["scope_active_generation_state"]
    active_built_revision = row["scope_active_generation_built_data_revision"]
    active_profile = row["scope_active_generation_profile_id"]
    live_source_count = row["scope_live_source_count"]
    scope_data_revision = row["scope_data_revision"]
    index_revision = row["scope_index_revision"]

    if scope_data_revision is None or index_revision is None:
        _fail("source_removals_format")
    active_fields = (active_state, active_built_revision, active_profile)
    if active_id is None:
        if any(value is not None for value in active_fields):
            _fail("source_removals_projection_mismatch")
    elif any(value is None for value in active_fields):
        _fail("source_removals_projection_mismatch")

    if live_source_count == 0:
        return
    if (
        active_id is None
        or active_state != "active"
        or active_built_revision != scope_data_revision
        or index_revision < 1
    ):
        _fail("source_removals_rebuild_required")
    if active_id == row["result_generation_id"] and (
        active_state != row["result_generation_state"]
        or active_profile != row["result_generation_profile_id"]
    ):
        _fail("source_removals_rebuild_required")


def build_source_removals(rows: Sequence[Mapping], bindings: Mapping) -> dict:
    """Build a canonical, hash-bound source-removals projection from row values."""
    binding = _validate_source_bindings(bindings, "source_removals_hash_mismatch")
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes, bytearray)):
        _fail("source_removals_format")
    if len(rows) > _MAX_ROWS:
        _fail("source_removals_limit")

    normalized_rows = [_source_row(row) for row in rows]
    by_key: dict[tuple[str, str, str, str], dict[str, object]] = {}
    for row in normalized_rows:
        key = tuple(row[field] for field in _SOURCE_KEY_FIELDS)
        if key in by_key:
            _fail("source_removals_duplicate")
        by_key[key] = row

    scopes: dict[tuple[str, str], tuple[object, ...]] = {}
    scope_fields = (
        "scope_live_source_count",
        "scope_active_generation_id",
        "scope_active_generation_state",
        "scope_active_generation_built_data_revision",
        "scope_active_generation_profile_id",
        "scope_index_revision",
        "scope_data_revision",
    )
    for row in normalized_rows:
        scope_key = (row["owner_id"], row["scope_id"])
        scope_state = tuple(row[field] for field in scope_fields)
        previous = scopes.setdefault(scope_key, scope_state)
        if previous != scope_state:
            _fail("source_removals_projection_mismatch")

    normalized_rows.sort(
        key=lambda row: tuple(row[field].encode("utf-8") for field in _SOURCE_KEY_FIELDS)
    )
    projection = {
        "format": "vka-source-removals-v1",
        **binding,
        "rows": normalized_rows,
    }
    projection["projection_sha256"] = _canonical_sha256(projection, "source_removals_format")
    if len(_json_bytes(projection, "source_removals_format")) > _MAX_BYTES:
        _fail("source_removals_limit")
    return projection


def build_privacy_manifests(instance_id: str | UUID, purges: Sequence[Mapping]) -> list[dict]:
    """Project topic-purge rows using PrivacyRepository.manifest semantics."""
    try:
        instance = _uuid_text(instance_id, "privacy_cleanup_format")
    except MigrationBindingError:
        _fail("privacy_cleanup_format")
    if not isinstance(purges, Sequence) or isinstance(purges, (str, bytes, bytearray)):
        _fail("privacy_cleanup_format")
    if len(purges) > _MAX_ROWS:
        _fail("privacy_cleanup_limit")

    manifests = []
    seen = set()
    for purge in purges:
        row = _exact_mapping(purge, _PURGE_KEYS, "privacy_cleanup_format")
        owner_id = _identifier(row["owner_id"], "privacy_cleanup_format")
        topic_id = _identifier(row["topic_id"], "privacy_cleanup_format")
        request_key = _uuid_text(row["request_key"], "privacy_cleanup_format")
        purged_at = _privacy_timestamp(row["purged_at"], "privacy_cleanup_format")
        key = (owner_id, topic_id)
        if key in seen:
            _fail("privacy_cleanup_binding_mismatch")
        seen.add(key)
        value = {
            "schema_version": 1,
            "instance_id": instance,
            "owner_id": owner_id,
            "topic_id": topic_id,
            "key": request_key,
            "purged_at": purged_at,
        }
        manifests.append(
            value | {"manifest_sha256": _canonical_sha256(value, "privacy_cleanup_format")}
        )

    manifests.sort(
        key=lambda item: (item["owner_id"].encode("utf-8"), item["topic_id"].encode("utf-8"))
    )
    return manifests


def _reject_json_float(_: str) -> object:
    _fail("privacy_cleanup_format")


def _reject_json_constant(_: str) -> object:
    _fail("privacy_cleanup_format")


def _unique_object_pairs(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            _fail("privacy_cleanup_format")
        result[key] = value
    return result


def _parse_cleanup(raw_bytes: bytes) -> dict:
    if raw_bytes is None:
        _fail("privacy_cleanup_missing")
    if type(raw_bytes) is not bytes:
        _fail("privacy_cleanup_format")
    if len(raw_bytes) > _MAX_BYTES:
        _fail("privacy_cleanup_limit")
    try:
        text = raw_bytes.decode("utf-8", errors="strict")
        value = json.loads(
            text,
            object_pairs_hook=_unique_object_pairs,
            parse_float=_reject_json_float,
            parse_constant=_reject_json_constant,
        )
    except MigrationBindingError:
        raise
    except (UnicodeError, json.JSONDecodeError, RecursionError, ValueError):
        _fail("privacy_cleanup_format")
    if type(value) is not dict:
        _fail("privacy_cleanup_format")
    return value


def _validate_privacy_manifest(manifest: object) -> dict[str, object]:
    value = _exact_mapping(manifest, _PRIVACY_MANIFEST_KEYS, "privacy_cleanup_format")
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        _fail("privacy_cleanup_format")
    instance_id = _uuid_text(value["instance_id"], "privacy_cleanup_format")
    owner_id = _identifier(value["owner_id"], "privacy_cleanup_format")
    topic_id = _identifier(value["topic_id"], "privacy_cleanup_format")
    key = _uuid_text(value["key"], "privacy_cleanup_format")
    purged_at = _privacy_timestamp(value["purged_at"], "privacy_cleanup_format")
    manifest_sha = _digest(value["manifest_sha256"], "privacy_cleanup_format")
    body = {
        "schema_version": 1,
        "instance_id": instance_id,
        "owner_id": owner_id,
        "topic_id": topic_id,
        "key": key,
        "purged_at": purged_at,
    }
    if _canonical_sha256(body, "privacy_cleanup_format") != manifest_sha:
        _fail("privacy_cleanup_format")
    return body | {"manifest_sha256": manifest_sha}


def _validate_privacy_manifest_list(manifests: object, code: str) -> list[dict[str, object]]:
    if not isinstance(manifests, Sequence) or isinstance(manifests, (str, bytes, bytearray)):
        _fail(code)
    if len(manifests) > _MAX_ROWS:
        _fail("privacy_cleanup_limit")
    result = [_validate_privacy_manifest(item) for item in manifests]
    keys = [(item["owner_id"], item["topic_id"]) for item in result]
    if len(set(keys)) != len(keys):
        _fail("privacy_cleanup_binding_mismatch")
    byte_keys = [(owner.encode("utf-8"), topic.encode("utf-8")) for owner, topic in keys]
    if byte_keys != sorted(byte_keys):
        _fail(code)
    return result


def _validate_privacy_source_identity(source: object, code: str) -> dict[str, object]:
    value = _exact_mapping(source, _PRIVACY_PREP_SOURCE_KEYS, code)
    root = value["root"]
    if type(root) is not str or not root.startswith("/") or "\0" in root:
        _fail(code)
    try:
        root.encode("utf-8")
    except UnicodeError:
        _fail(code)
    if any(part == ".." for part in root.split("/")):
        _fail(code)
    for field in ("device", "inode"):
        if type(value[field]) is not int or value[field] < 0:
            _fail(code)
    return {
        "root": root,
        "device": value["device"],
        "inode": value["inode"],
        "system_id": _system_id(value["system_id"], code),
        "local_config_sha256": _digest(value["local_config_sha256"], code),
    }


def _validate_privacy_prep_bindings(bindings: object) -> dict[str, object]:
    value = _exact_mapping(bindings, _PRIVACY_PREP_BINDING_KEYS, "privacy_cleanup_format")
    return {
        "source": _validate_privacy_source_identity(value["source"], "privacy_cleanup_format"),
        "profile_sha256": _digest(value["profile_sha256"], "privacy_cleanup_format"),
        "preflight_report_sha256": _digest(
            value["preflight_report_sha256"], "privacy_cleanup_format"
        ),
        "backup_manifest_sha256": _digest(
            value["backup_manifest_sha256"], "privacy_cleanup_format"
        ),
        "backup_dump_sha256": _digest(value["backup_dump_sha256"], "privacy_cleanup_format"),
    }


def _parse_privacy_prep_report(raw_bytes: bytes) -> dict:
    if raw_bytes is None:
        _fail("privacy_cleanup_missing")
    if type(raw_bytes) is not bytes:
        _fail("privacy_cleanup_format")
    if len(raw_bytes) > _MAX_PREP_REPORT_BYTES:
        _fail("privacy_cleanup_limit")
    try:
        text = raw_bytes.decode("utf-8", errors="strict")
        value = json.loads(
            text,
            object_pairs_hook=_unique_object_pairs,
            parse_float=_reject_json_float,
            parse_constant=_reject_json_constant,
        )
    except MigrationBindingError:
        raise
    except (UnicodeError, json.JSONDecodeError, RecursionError, ValueError):
        _fail("privacy_cleanup_format")
    if type(value) is not dict:
        _fail("privacy_cleanup_format")
    return value


def _validate_prep_checked_at(value: object) -> str:
    checked_at = _privacy_timestamp(value, "privacy_cleanup_format")
    parsed = datetime.fromisoformat(checked_at)
    if parsed.utcoffset() != UTC.utcoffset(parsed):
        _fail("privacy_cleanup_format")
    return checked_at


def validate_privacy_projection(
    raw_bytes: bytes, privacy_manifests: Sequence[Mapping], bindings: Mapping
) -> dict:
    """Validate a privacy-cleanup prep report against the final-bind snapshot.

    Returns ``prep_report``, ``prep_report_bytes_sha256`` and the verified
    ``privacy_projection_sha256``. Filesystem permissions remain the CLI's job.
    """
    report = _parse_privacy_prep_report(raw_bytes)
    binding = _validate_privacy_prep_bindings(bindings)
    if set(report) != _PRIVACY_PREP_REPORT_KEYS:
        _fail("privacy_cleanup_format")
    if (
        type(report["format"]) is not str
        or report["format"] != "vka-privacy-cleanup-prep-v1"
        or type(report["status"]) is not str
        or report["status"] != "privacy_cleanup_prepared"
    ):
        _fail("privacy_cleanup_format")

    _validate_prep_checked_at(report["checked_at"])
    report_source = _validate_privacy_source_identity(report["source"], "privacy_cleanup_format")
    report_hashes = {
        field: _digest(report[field], "privacy_cleanup_format")
        for field in (
            "profile_sha256",
            "preflight_report_sha256",
            "backup_manifest_sha256",
            "backup_dump_sha256",
        )
    }
    projection_sha = _digest(report["privacy_projection_sha256"], "privacy_cleanup_format")

    expected_manifests = _validate_privacy_manifest_list(
        privacy_manifests, "privacy_cleanup_format"
    )
    report_manifests = _validate_privacy_manifest_list(
        report["privacy_manifests"], "privacy_cleanup_format"
    )
    if _canonical_sha256(report_manifests, "privacy_cleanup_format") != projection_sha:
        _fail("privacy_cleanup_format")
    if report_manifests != expected_manifests:
        _fail("privacy_cleanup_binding_mismatch")

    if report_source != binding["source"] or report_hashes != {
        field: binding[field] for field in report_hashes
    }:
        _fail("privacy_cleanup_binding_mismatch")
    return {
        "prep_report": report,
        "prep_report_bytes_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "privacy_projection_sha256": projection_sha,
    }


def _validate_cleanup_bindings(bindings: object) -> dict[str, str]:
    value = _exact_mapping(bindings, _SOURCE_BINDING_KEYS, "privacy_cleanup_format")
    return {
        "instance_id": _uuid_text(value["instance_id"], "privacy_cleanup_format"),
        "source_system_id": _system_id(value["source_system_id"], "privacy_cleanup_format"),
        "backup_manifest_sha256": _digest(
            value["backup_manifest_sha256"], "privacy_cleanup_format"
        ),
        "backup_dump_sha256": _digest(value["backup_dump_sha256"], "privacy_cleanup_format"),
    }


def _cleanup_topic(value: object) -> dict:
    topic = _exact_mapping(value, _CLEANUP_TOPIC_KEYS, "privacy_cleanup_format")
    owner_id = _identifier(topic["owner_id"], "privacy_cleanup_format")
    topic_id = _identifier(topic["topic_id"], "privacy_cleanup_format")
    request_key = _uuid_text(topic["request_key"], "privacy_cleanup_format")
    manifest_sha = _digest(topic["privacy_manifest_sha256"], "privacy_cleanup_format")
    copies = topic["copies"]
    confirmation = topic["operator_confirms_no_unlisted_copies"]
    if type(copies) is not list:
        _fail("privacy_cleanup_format")
    if type(confirmation) is not bool:
        _fail("privacy_cleanup_format")
    if not confirmation:
        _fail("privacy_cleanup_unlisted_copies")
    return {
        "owner_id": owner_id,
        "topic_id": topic_id,
        "request_key": request_key,
        "privacy_manifest_sha256": manifest_sha,
        "copies": copies,
        "operator_confirms_no_unlisted_copies": confirmation,
    }


def _validate_copy(value: object, current_backups: tuple[str, str]) -> dict:
    item = _exact_mapping(value, _CLEANUP_COPY_KEYS, "privacy_cleanup_format")
    copy_id = item["copy_id"]
    if type(copy_id) is not str or _COPY_ID_RE.fullmatch(copy_id) is None:
        _fail("privacy_cleanup_format")
    location = item["location_label"]
    if type(location) is not str or not location.strip() or "\0" in location:
        _fail("privacy_cleanup_format")
    try:
        location_size = len(location.encode("utf-8"))
    except UnicodeError:
        _fail("privacy_cleanup_format")
    if not 1 <= location_size <= 256 or any(
        unicodedata.category(char) == "Cc" for char in location
    ):
        _fail("privacy_cleanup_format")
    manifest_sha = _digest(item["backup_manifest_sha256"], "privacy_cleanup_format")
    dump_sha = _digest(item["backup_dump_sha256"], "privacy_cleanup_format")
    if (manifest_sha, dump_sha) == current_backups:
        _fail("privacy_cleanup_binding_mismatch")
    disposition = item["disposition"]
    if type(disposition) is not str or disposition not in {"deleted", "retained", "unknown"}:
        _fail("privacy_cleanup_format")
    receipt = item["cleanup_receipt_sha256"]
    if receipt is not None:
        receipt = _digest(receipt, "privacy_cleanup_format")
    if disposition != "deleted" or receipt is None:
        _fail("privacy_cleanup_not_deleted")
    return {
        "copy_id": copy_id,
        "location_label": location,
        "backup_manifest_sha256": manifest_sha,
        "backup_dump_sha256": dump_sha,
        "disposition": disposition,
        "cleanup_receipt_sha256": receipt,
    }


def validate_backup_cleanup(
    raw_bytes: bytes, privacy_manifests: Sequence[Mapping], bindings: Mapping
) -> dict:
    """Parse and validate raw cleanup JSON without touching the filesystem.

    Returns ``cleanup``, ``cleanup_bytes_sha256``, ``cleanup_canonical_sha256``,
    ``topic_count`` and ``copy_count``. The caller still owns secure file reads
    and permission/ownership checks.
    """
    cleanup = _parse_cleanup(raw_bytes)
    binding = _validate_cleanup_bindings(bindings)
    if len(raw_bytes) > _MAX_BYTES:
        _fail("privacy_cleanup_limit")
    if set(cleanup) != _CLEANUP_TOP_KEYS:
        _fail("privacy_cleanup_format")
    if cleanup["format"] != "vka-backup-cleanup-v1":
        _fail("privacy_cleanup_format")
    if type(cleanup["format"]) is not str:
        _fail("privacy_cleanup_format")
    if type(cleanup["topics"]) is not list:
        _fail("privacy_cleanup_format")
    if len(cleanup["topics"]) > _MAX_ROWS:
        _fail("privacy_cleanup_limit")

    for field in ("instance_id",):
        cleanup[field] = _uuid_text(cleanup[field], "privacy_cleanup_format")
    cleanup["source_system_id"] = _system_id(cleanup["source_system_id"], "privacy_cleanup_format")
    cleanup["backup_manifest_sha256"] = _digest(
        cleanup["backup_manifest_sha256"], "privacy_cleanup_format"
    )
    cleanup["backup_dump_sha256"] = _digest(cleanup["backup_dump_sha256"], "privacy_cleanup_format")

    for field in _SOURCE_BINDING_KEYS:
        if cleanup[field] != binding[field]:
            _fail("privacy_cleanup_binding_mismatch")

    if not isinstance(privacy_manifests, Sequence) or isinstance(
        privacy_manifests, (str, bytes, bytearray)
    ):
        _fail("privacy_cleanup_format")
    if len(privacy_manifests) > _MAX_ROWS:
        _fail("privacy_cleanup_limit")
    expected = {}
    for raw_manifest in privacy_manifests:
        manifest = _validate_privacy_manifest(raw_manifest)
        if manifest["instance_id"] != binding["instance_id"]:
            _fail("privacy_cleanup_binding_mismatch")
        topic_key = (manifest["owner_id"], manifest["topic_id"])
        if topic_key in expected:
            _fail("privacy_cleanup_binding_mismatch")
        expected[topic_key] = manifest
    if len(cleanup["topics"]) != len(expected):
        _fail("privacy_cleanup_binding_mismatch")

    topics = []
    seen_topics = set()
    seen_copy_ids = set()
    total_copies = 0
    for raw_topic in cleanup["topics"]:
        topic = _cleanup_topic(raw_topic)
        topic_key = (topic["owner_id"], topic["topic_id"])
        if topic_key in seen_topics:
            _fail("privacy_cleanup_binding_mismatch")
        seen_topics.add(topic_key)
        topics.append(topic)

        manifest = expected.get(topic_key)
        if manifest is None:
            _fail("privacy_cleanup_binding_mismatch")
        if (
            topic["request_key"] != manifest["key"]
            or topic["privacy_manifest_sha256"] != manifest["manifest_sha256"]
            or manifest["instance_id"] != cleanup["instance_id"]
        ):
            _fail("privacy_cleanup_binding_mismatch")

        raw_copies = topic["copies"]
        total_copies += len(raw_copies)
        if total_copies > _MAX_COPIES:
            _fail("privacy_cleanup_limit")
        current_backups = (binding["backup_manifest_sha256"], binding["backup_dump_sha256"])
        copies = [_validate_copy(copy, current_backups) for copy in raw_copies]
        for copy in copies:
            if copy["copy_id"] in seen_copy_ids:
                _fail("privacy_cleanup_duplicate_copy")
            seen_copy_ids.add(copy["copy_id"])
        copy_order = [item["copy_id"].encode("utf-8") for item in copies]
        if copy_order != sorted(copy_order):
            _fail("privacy_cleanup_format")
        topic["copies"] = copies

    topic_order = [
        (topic["owner_id"].encode("utf-8"), topic["topic_id"].encode("utf-8")) for topic in topics
    ]
    if topic_order != sorted(topic_order):
        _fail("privacy_cleanup_format")
    if seen_topics != set(expected):
        _fail("privacy_cleanup_binding_mismatch")
    cleanup["topics"] = topics

    canonical = _json_bytes(cleanup, "privacy_cleanup_format")
    if len(canonical) > _MAX_BYTES:
        _fail("privacy_cleanup_limit")
    return {
        "cleanup": cleanup,
        "cleanup_bytes_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "cleanup_canonical_sha256": hashlib.sha256(canonical).hexdigest(),
        "topic_count": len(topics),
        "copy_count": total_copies,
    }

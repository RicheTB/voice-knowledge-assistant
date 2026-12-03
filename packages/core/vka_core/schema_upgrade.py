"""Pinned, fail-closed checks for the supported 0.37.0 source backup profile.

This verifies schema/content conformance only. It cannot authenticate which
binary created a backup. Database checks are read-only and must run against an
isolated PostgreSQL 17 source or a fresh restore before SQL 006 is applied.
"""

import hashlib
import json
import math
import re
from datetime import datetime
from pathlib import Path

_PROFILE_SHA256 = "9df59c9235c68e8a2e7a96f2af58846503d77e48bf2745c7e82f8d671b8d5c47"
_SOURCE_VERSION = "0.37.0"
_SOURCE_COMMIT = "79f4783de765abe7b398fca6699b7e6b1b6aa86f"
_PROFILE_PATH = (
    Path(__file__).resolve().parents[3] / "evals/schema-upgrade-v1/source-profile-0.37.0.json"
)
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_MANIFEST_KEYS = frozenset(
    {
        "format",
        "package_version",
        "created_at",
        "snapshot_at",
        "dump",
        "migrations",
        "inventory",
        "resources",
        "artifacts",
        "elapsed_seconds",
        "settings",
        "external_reconciliation_required",
        "credentials_included",
    }
)
_SCHEMAS = frozenset({"vka_queue", "vka_vector", "vka_chat", "vka_billing"})
_ROOT_CONFIG_KEYS = frozenset(
    {
        "format",
        "uid",
        "root",
        "pg_bin",
        "redis_bin",
        "web_dist",
        "model_root",
        "assets",
        "api_port",
        "system_id",
        "restore_hold",
        "ready",
        "pg_config",
        "prerequisites",
    }
)
_PG_CONFIG_KEYS = frozenset(
    {"postgresql.conf", "postgresql.auto.conf", "pg_hba.conf", "pg_ident.conf"}
)


def _object_pairs(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("source_profile_invalid")
        value[key] = item
    return value


def _digest(value):
    return type(value) is str and _HASH.fullmatch(value) is not None


def load_source_profile():
    """Load only the in-repository profile whose exact bytes are pinned here."""
    try:
        if _PROFILE_PATH.is_symlink() or not _PROFILE_PATH.is_file():
            raise ValueError
        raw = _PROFILE_PATH.read_bytes()
        if len(raw) > 64 * 1024 or hashlib.sha256(raw).hexdigest() != _PROFILE_SHA256:
            raise ValueError
        profile = json.loads(raw.decode("utf-8"), object_pairs_hook=_object_pairs)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
        raise ValueError("source_profile_invalid") from None
    _validate_profile(profile)
    return profile


def source_profile_sha256():
    """Return the pinned SHA256 of the profile's exact on-disk bytes."""
    load_source_profile()
    return _PROFILE_SHA256


def _validate_profile(profile):
    if (
        type(profile) is not dict
        or set(profile)
        != {
            "format",
            "profile_kind",
            "package_version",
            "backup_format",
            "environment",
            "source_commit",
            "migrations",
        }
        or type(profile["format"]) is not int
        or profile["format"] != 1
        or profile["profile_kind"]
        != "schema-content-conformance-only; does-not-authenticate-backup-producer"
        or profile["package_version"] != _SOURCE_VERSION
        or type(profile["backup_format"]) is not int
        or profile["backup_format"] != 3
        or profile["source_commit"] != _SOURCE_COMMIT
    ):
        raise ValueError("source_profile_invalid")
    if profile["environment"] != {
        "postgres_major": 17,
        "extensions": {"vector": {"version": "0.8.6", "schema": "public"}},
    }:
        raise ValueError("source_profile_invalid")
    migrations = profile["migrations"]
    if type(migrations) is not dict or set(migrations) != _SCHEMAS:
        raise ValueError("source_profile_invalid")
    for schema, versions in migrations.items():
        if (
            type(versions) is not dict
            or not versions
            or len(versions) > 32
            or any(
                type(name) is not str
                or not re.fullmatch(r"00[1-9]_[a-z0-9_]+\.sql", name)
                or not _digest(digest)
                for name, digest in versions.items()
            )
        ):
            raise ValueError("source_profile_invalid")


def _timestamp(value):
    if type(value) is not str:
        return False
    try:
        return datetime.fromisoformat(value).tzinfo is not None
    except (ValueError, OverflowError):
        return False


def _inventory_shape(value):
    if type(value) is not dict or not value or len(value) > 10_000:
        return False
    for name, entry in value.items():
        if type(name) is not str or not name or type(entry) is not dict:
            return False
        if name == "__catalog__":
            if not entry or len(entry) > 32:
                return False
            continue
        if set(entry) == {"rows", "sha256"}:
            if type(entry["rows"]) is not int or entry["rows"] < 0 or not _digest(entry["sha256"]):
                return False
        elif set(entry) == {"sequence"}:
            sequence = entry["sequence"]
            if (
                type(sequence) is not list
                or len(sequence) != 2
                or type(sequence[0]) is not int
                or type(sequence[1]) is not bool
            ):
                return False
        else:
            return False
    return "__catalog__" in value


def _artifacts_shape(value):
    keys = {
        "assets",
        "web",
        "installed",
        "python",
        "launcher",
        "snapshot_helper",
        "pyproject",
        "uv_lock",
    }
    if type(value) is not dict or set(value) != keys:
        return False
    for name in ("assets", "launcher", "snapshot_helper", "pyproject", "uv_lock"):
        entry = value[name]
        if (
            type(entry) is not dict
            or set(entry) != {"sha256", "bytes"}
            or not _digest(entry["sha256"])
            or type(entry["bytes"]) is not int
            or entry["bytes"] < 0
        ):
            return False
    web = value["web"]
    if type(web) is not dict or "index.html" not in web or len(web) > 512:
        return False
    total_web_bytes = 0
    for path, entry in web.items():
        if (
            type(path) is not str
            or "\\" in path
            or "\x00" in path
            or any(part in {"", ".", ".."} for part in path.split("/"))
        ):
            return False
        if (
            type(entry) is not dict
            or set(entry) != {"sha256", "bytes"}
            or not _digest(entry["sha256"])
            or type(entry["bytes"]) is not int
            or entry["bytes"] < 0
        ):
            return False
        total_web_bytes += entry["bytes"]
    if total_web_bytes > 64 * 1024**2:
        return False
    installed = value["installed"]
    if (
        type(installed) is not dict
        or installed.get("voice-knowledge-assistant") != _SOURCE_VERSION
        or any(
            type(name) is not str
            or not name.strip()
            or type(version) is not str
            or not version.strip()
            for name, version in installed.items()
        )
        or type(value["python"]) is not str
        or not value["python"].strip()
    ):
        return False
    return True


def _resources_shape(value):
    if type(value) is not dict or not value or len(value) > 20_000:
        return False
    for name, digest in value.items():
        parts = name.split("/") if type(name) is str else []
        if (
            len(parts) < 2
            or parts[0] not in {"vka_core", "vka_api", "vka_worker"}
            or any(part in {"", ".", ".."} for part in parts)
            or not name.endswith((".py", ".sql"))
            or not _digest(digest)
        ):
            return False
    return True


def _settings_shape(value):
    keys = {"pg_bin", "redis_bin", "web_dist", "model_root", "assets", "api_port"}
    if type(value) is not dict or set(value) != keys:
        return False
    for name in keys - {"api_port"}:
        path = value[name]
        if (
            type(path) is not str
            or not path.startswith("/")
            or "\\" in path
            or "\x00" in path
            or ".." in Path(path).parts
        ):
            return False
    return type(value["api_port"]) is int and 1024 <= value["api_port"] <= 65535


def source_postgres_spec(config, root, uid):
    """Validate the FORMAT3 root config and return only the PG-only handoff."""
    try:
        root = Path(root)
    except (TypeError, ValueError):
        raise ValueError("source_root_config_rejected") from None
    root_text = str(root)
    pg_config = config.get("pg_config") if type(config) is dict else None
    if (
        type(config) is not dict
        or set(config) != _ROOT_CONFIG_KEYS
        or type(config["format"]) is not int
        or config["format"] != 3
        or type(config["uid"]) is not int
        or config["uid"] != uid
        or type(uid) is not int
        or not root.is_absolute()
        or ".." in root.parts
        or config["root"] != root_text
        or type(config["ready"]) is not bool
        or not config["ready"]
        or type(config["restore_hold"]) is not bool
        or config["restore_hold"]
        or type(config["api_port"]) is not int
        or not 1024 <= config["api_port"] <= 65535
        or type(config["system_id"]) is not str
        or not config["system_id"].isdigit()
        or config["system_id"].startswith("0")
        or not _artifacts_shape(config["prerequisites"])
        or config["prerequisites"]["installed"]["voice-knowledge-assistant"] != _SOURCE_VERSION
        or type(pg_config) is not dict
        or set(pg_config) != _PG_CONFIG_KEYS
        or any(not _digest(value) for value in pg_config.values())
    ):
        raise ValueError("source_root_config_rejected")
    paths = {}
    for key in ("pg_bin", "redis_bin", "web_dist", "model_root", "assets"):
        value = config[key]
        path = Path(value) if type(value) is str else None
        if (
            path is None
            or not path.is_absolute()
            or value != str(path)
            or ".." in path.parts
            or "\x00" in value
            or "\n" in value
            or "\r" in value
            or "'" in value
        ):
            raise ValueError("source_root_config_rejected")
        paths[key] = str(path)
    return {
        "root": root_text,
        "pgdata": str(root / "pgdata"),
        "socket_dir": str(root / "socket"),
        "pg_bin": paths["pg_bin"],
        "system_id": config["system_id"],
    }


def verify_source_manifest(manifest, actual_dump_sha256):
    """Validate the fixed 0.37.0 FORMAT3 manifest and bind its dump bytes."""
    profile = load_source_profile()
    if (
        type(manifest) is not dict
        or set(manifest) != _MANIFEST_KEYS
        or type(manifest["format"]) is not int
        or manifest["format"] != profile["backup_format"]
        or manifest["package_version"] != _SOURCE_VERSION
        or not _timestamp(manifest["created_at"])
        or not _timestamp(manifest["snapshot_at"])
        or not _digest(actual_dump_sha256)
        or manifest["dump"] != actual_dump_sha256
        or manifest["migrations"] != profile["migrations"]
        or not _inventory_shape(manifest["inventory"])
        or not _resources_shape(manifest["resources"])
        or not _artifacts_shape(manifest["artifacts"])
        or not _settings_shape(manifest["settings"])
        or type(manifest["elapsed_seconds"]) not in (int, float)
        or not math.isfinite(manifest["elapsed_seconds"])
        or manifest["elapsed_seconds"] < 0
        or manifest["external_reconciliation_required"] is not True
        or manifest["credentials_included"] is not False
    ):
        raise ValueError("source_manifest_rejected")
    return {
        "package_version": _SOURCE_VERSION,
        "backup_format": profile["backup_format"],
        "dump_sha256": actual_dump_sha256,
        "profile_sha256": _PROFILE_SHA256,
        "profile_kind": profile["profile_kind"],
    }


def verify_source_database(conn):
    """Check a restored source snapshot's PG17, extension and four migration ledgers."""
    profile = load_source_profile()
    try:
        version_num = int(conn.execute("SHOW server_version_num").fetchone()[0])
        if version_num // 10_000 != profile["environment"]["postgres_major"]:
            raise ValueError
        extension = conn.execute(
            "SELECT e.extversion,n.nspname FROM pg_extension e "
            "JOIN pg_namespace n ON n.oid=e.extnamespace WHERE e.extname='vector'"
        ).fetchone()
        expected = profile["environment"]["extensions"]["vector"]
        if extension != (expected["version"], expected["schema"]):
            raise ValueError
        for schema, expected_migrations in profile["migrations"].items():
            rows = conn.execute(f'SELECT version,checksum FROM "{schema}".migrations').fetchall()
            actual = dict(rows)
            if len(rows) != len(actual) or actual != expected_migrations:
                raise ValueError
    except Exception:
        raise ValueError("source_database_profile_mismatch") from None
    return {"postgres_major": 17, "vector_version": "0.8.6", "migrations": profile["migrations"]}

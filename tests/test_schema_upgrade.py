from copy import deepcopy
from datetime import datetime, timezone

import pytest
from vka_core.schema_upgrade import (
    load_source_profile,
    source_postgres_spec,
    verify_source_database,
    verify_source_manifest,
)

HASH = "a" * 64


def manifest():
    return {
        "format": 3,
        "package_version": "0.37.0",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "snapshot_at": datetime.now(timezone.utc).isoformat(),
        "dump": HASH,
        "migrations": deepcopy(load_source_profile()["migrations"]),
        "inventory": {
            "vka_queue.jobs": {"rows": 0, "sha256": HASH},
            "__catalog__": {"format": 1},
        },
        "resources": {"vka_core/example.py": HASH},
        "artifacts": {
            "assets": {"sha256": HASH, "bytes": 1},
            "web": {"index.html": {"sha256": HASH, "bytes": 1}},
            "installed": {"voice-knowledge-assistant": "0.37.0"},
            "python": "3.11.16",
            "launcher": {"sha256": HASH, "bytes": 1},
            "snapshot_helper": {"sha256": HASH, "bytes": 1},
            "pyproject": {"sha256": HASH, "bytes": 1},
            "uv_lock": {"sha256": HASH, "bytes": 1},
        },
        "elapsed_seconds": 1.25,
        "settings": {
            "pg_bin": "/synthetic/pg/bin",
            "redis_bin": "/synthetic/redis",
            "web_dist": "/synthetic/web",
            "model_root": "/synthetic/model",
            "assets": "/synthetic/assets",
            "api_port": 8000,
        },
        "external_reconciliation_required": True,
        "credentials_included": False,
    }


def test_fixed_profile_hash_and_explicit_non_authentication_claim():
    profile = load_source_profile()
    assert profile["package_version"] == "0.37.0"
    assert profile["backup_format"] == 3
    assert profile["environment"]["postgres_major"] == 17
    assert "does-not-authenticate-backup-producer" in profile["profile_kind"]


def test_manifest_is_bound_to_exact_source_profile_and_dump_digest():
    value = manifest()
    receipt = verify_source_manifest(value, HASH)
    assert receipt["package_version"] == "0.37.0"
    assert receipt["backup_format"] == 3
    assert receipt["dump_sha256"] == HASH


@pytest.mark.parametrize(
    "field,mutation",
    [
        ("format", lambda value: value.__setitem__("format", True)),
        ("package_version", lambda value: value.__setitem__("package_version", "0.38.0")),
        ("dump", lambda value: value.__setitem__("dump", "b" * 64)),
        (
            "migrations",
            lambda value: value["migrations"]["vka_vector"].pop("005_topic_privacy.sql"),
        ),
        ("inventory", lambda value: value["inventory"].clear()),
        ("credentials_included", lambda value: value.__setitem__("credentials_included", True)),
        (
            "external_reconciliation_required",
            lambda value: value.__setitem__("external_reconciliation_required", False),
        ),
        ("elapsed_seconds", lambda value: value.__setitem__("elapsed_seconds", float("inf"))),
        ("settings", lambda value: value["settings"].__setitem__("pg_bin", "/safe/../escape")),
    ],
)
def test_manifest_rejects_profile_drift_and_malformed_structure(field, mutation):
    value = manifest()
    mutation(value)
    with pytest.raises(ValueError, match="^source_manifest_rejected$"):
        verify_source_manifest(value, HASH)


def test_manifest_rejects_actual_dump_hash_mismatch():
    with pytest.raises(ValueError, match="^source_manifest_rejected$"):
        verify_source_manifest(manifest(), "b" * 64)


def root_config(root="/synthetic/source"):
    value = manifest()
    return {
        "format": 3,
        "uid": 501,
        "root": root,
        "pg_bin": "/synthetic/pg/bin",
        "redis_bin": "/synthetic/redis",
        "web_dist": "/synthetic/web",
        "model_root": "/synthetic/model",
        "assets": "/synthetic/assets",
        "api_port": 8000,
        "system_id": "123456789",
        "restore_hold": False,
        "ready": True,
        "pg_config": {
            "postgresql.conf": HASH,
            "postgresql.auto.conf": HASH,
            "pg_hba.conf": HASH,
            "pg_ident.conf": HASH,
        },
        "prerequisites": value["artifacts"],
    }


def test_source_root_config_reduces_to_pg_only_paths():
    value = root_config()
    assert source_postgres_spec(value, "/synthetic/source", 501) == {
        "root": "/synthetic/source",
        "pgdata": "/synthetic/source/pgdata",
        "socket_dir": "/synthetic/source/socket",
        "pg_bin": "/synthetic/pg/bin",
        "system_id": "123456789",
    }


@pytest.mark.parametrize(
    "mutation",
    [
        lambda value: value.__setitem__("format", True),
        lambda value: value.__setitem__("uid", 502),
        lambda value: value.__setitem__("restore_hold", True),
        lambda value: value.__setitem__("ready", False),
        lambda value: value.__setitem__("system_id", "0123"),
        lambda value: value.__setitem__("root", "/synthetic/other"),
        lambda value: value["pg_config"].__setitem__("pg_hba.conf", "G" * 64),
        lambda value: value.__setitem__("pg_bin", "/synthetic/../outside"),
        lambda value: value.pop("prerequisites"),
        lambda value: value["prerequisites"]["installed"].__setitem__(
            "voice-knowledge-assistant", "0.38.0"
        ),
        lambda value: value.__setitem__("unknown", True),
    ],
)
def test_source_root_config_rejects_identity_and_shape_drift(mutation):
    value = root_config()
    mutation(value)
    with pytest.raises(ValueError, match="^source_root_config_rejected$"):
        source_postgres_spec(value, "/synthetic/source", 501)


@pytest.mark.parametrize("key", ["pg_bin", "redis_bin", "web_dist", "model_root", "assets"])
def test_source_root_config_rejects_noncanonical_resource_paths(key):
    value = root_config()
    value[key] = value[key].replace("/synthetic/", "/synthetic/./", 1)
    with pytest.raises(ValueError, match="^source_root_config_rejected$"):
        source_postgres_spec(value, "/synthetic/source", 501)


class _Result:
    def __init__(self, row=None, rows=None):
        self.row = row
        self.rows = rows or []

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.rows


class _SourceConnection:
    def __init__(self, *, server_version="170011", extension=("0.8.6", "public"), drift=None):
        self.server_version = server_version
        self.extension = extension
        self.drift = drift

    def execute(self, statement):
        if statement == "SHOW server_version_num":
            return _Result((self.server_version,))
        if "FROM pg_extension" in statement:
            return _Result(self.extension)
        schema = statement.split('"')[1]
        migrations = load_source_profile()["migrations"][schema]
        rows = list(migrations.items())
        if schema == self.drift:
            rows.pop()
        return _Result(rows=rows)


def test_database_profile_checks_pg17_extension_and_all_four_migration_ledgers():
    result = verify_source_database(_SourceConnection())
    assert result["postgres_major"] == 17
    assert result["vector_version"] == "0.8.6"
    assert set(result["migrations"]) == {"vka_queue", "vka_vector", "vka_chat", "vka_billing"}


@pytest.mark.parametrize(
    "connection",
    [
        _SourceConnection(server_version="160011"),
        _SourceConnection(extension=("0.8.6", "custom")),
        _SourceConnection(extension=("0.8.5", "public")),
        _SourceConnection(drift="vka_chat"),
    ],
)
def test_database_profile_rejects_wrong_pg_extension_or_migration_ledger(connection):
    with pytest.raises(ValueError, match="^source_database_profile_mismatch$"):
        verify_source_database(connection)

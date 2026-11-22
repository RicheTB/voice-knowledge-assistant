import contextlib
import importlib.util
import json
import os
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from vka_core import embedding_eval, recovery_audit, schema_upgrade

SPEC = importlib.util.spec_from_file_location(
    "local_mvp", Path(__file__).parents[1] / "scripts/local_mvp.py"
)
local = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(local)

HASH = "a" * 64


class _Result:
    def __init__(self, value):
        self.value = value

    def fetchone(self):
        return self.value if isinstance(self.value, tuple) else (self.value,)


class _Connection:
    def __init__(self, clients=(0, 0), pending=0, stale=0, bad_tasks=0, incomplete=0, total=0):
        self.clients = iter(clients)
        self.removal_counts = (total, pending, stale, bad_tasks, incomplete)
        self.statements = []

    def execute(self, statement, params=None):
        self.statements.append((statement, params))
        if "system_identifier" in statement:
            return _Result("123456789")
        if "pg_stat_activity" in statement:
            return _Result(next(self.clients))
        if "bounded_removals" in statement:
            return _Result(self.removal_counts)
        return _Result(None)


def _root(tmp_path):
    root = tmp_path / "source"
    root.mkdir(mode=0o700)
    for directory in ("pgdata", "socket", "redis"):
        (root / directory).mkdir(mode=0o700)
    for name in (
        "postgresql.conf",
        "postgresql.auto.conf",
        "pg_hba.conf",
        "pg_ident.conf",
    ):
        (root / "pgdata" / name).write_text("synthetic profile\n")
        os.chmod(root / "pgdata" / name, 0o600)
    (root / "postgres.log").touch(mode=0o600)
    prereqs = {
        name: {"sha256": HASH, "bytes": 1}
        for name in ("assets", "launcher", "snapshot_helper", "pyproject", "uv_lock")
    }
    prereqs.update(
        web={"index.html": {"sha256": HASH, "bytes": 1}},
        installed={"voice-knowledge-assistant": "0.37.0"},
        python="3.11.16",
    )
    config = {
        "format": 3,
        "uid": os.getuid(),
        "root": str(root),
        "pg_bin": "/synthetic/pg/bin",
        "redis_bin": "/synthetic/redis",
        "web_dist": "/synthetic/web",
        "model_root": "/synthetic/models",
        "assets": "/synthetic/assets",
        "api_port": 8000,
        "system_id": "123456789",
        "restore_hold": False,
        "ready": True,
        "pg_config": {
            name: HASH
            for name in (
                "postgresql.conf",
                "postgresql.auto.conf",
                "pg_hba.conf",
                "pg_ident.conf",
            )
        },
        "prerequisites": prereqs,
    }
    path = root / "local.json"
    path.write_text(json.dumps(config))
    os.chmod(path, 0o600)
    return root, config


def _patch_preflight(monkeypatch, connection):
    @contextlib.contextmanager
    def source_database(spec, pg_config):
        assert set(spec) == {"root", "pgdata", "socket_dir", "pg_bin", "system_id"}
        assert pg_config == _patch_preflight.config["pg_config"]
        yield connection

    _patch_preflight.config = None

    def set_config(value):
        _patch_preflight.config = value

    monkeypatch.setattr(local, "source_database", source_database)
    monkeypatch.setattr(local, "assert_source_runtime_stopped", lambda *args: None)
    monkeypatch.setattr(local, "_source_status_stopped", lambda *args: None)
    monkeypatch.setattr(local, "_source_socket_clean", lambda *args: None)
    monkeypatch.setattr(
        local, "pg_configuration", lambda root: _patch_preflight.config["pg_config"]
    )
    monkeypatch.setattr(
        schema_upgrade,
        "verify_source_database",
        lambda conn: {
            "postgres_major": 17,
            "vector_version": "0.8.6",
            "migrations": schema_upgrade.load_source_profile()["migrations"],
        },
    )
    monkeypatch.setattr(
        recovery_audit,
        "capture",
        lambda conn, owner_id: {
            "sha256": HASH,
            "tables": {"operations": []},
        },
    )
    monkeypatch.setattr(recovery_audit, "_ledger_checks", lambda tables: [])
    return set_config


def _args(root, output):
    return type("Args", (), {"source_root": root, "output": output})()


def test_inspect_source_writes_private_content_free_report(tmp_path, monkeypatch):
    root, config = _root(tmp_path)
    output = tmp_path / "source-preflight.json"
    connection = _Connection()
    set_config = _patch_preflight(monkeypatch, connection)
    set_config(config)

    result = local.inspect_source(_args(root, output))

    report = json.loads(output.read_text())
    assert result == {"status": "source_preflight_passed", "report": str(output)}
    assert report["source"]["system_id"] == "123456789"
    assert report["profile_sha256"] == schema_upgrade.source_profile_sha256()
    assert report["backup_bound"] is False
    assert "normalized_text" not in output.read_text()
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert connection.statements[0][0] == (
        "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
    )
    assert not (root / "pgdata/postmaster.pid").exists()


def test_report_is_removed_if_directory_fsync_fails_after_publication(tmp_path, monkeypatch):
    output = tmp_path / "report.json"
    original_fsync = local.os.fsync
    calls = 0

    def fail_publish_sync(fd):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("synthetic directory fsync failure")
        return original_fsync(fd)

    monkeypatch.setattr(local.os, "fsync", fail_publish_sync)
    with pytest.raises(OSError, match="synthetic directory fsync failure"):
        local._write_private_report(output, {"status": "synthetic"})
    assert calls == 3  # temp fsync, failed publish fsync, rollback directory fsync
    assert not output.exists()
    assert not list(tmp_path.glob(".preflight-*"))


def test_report_is_removed_if_signal_arrives_immediately_after_link(tmp_path, monkeypatch):
    output = tmp_path / "report.json"
    original_link = local.os.link

    def link_then_interrupt(*args, **kwargs):
        original_link(*args, **kwargs)
        raise KeyboardInterrupt

    monkeypatch.setattr(local.os, "link", link_then_interrupt)
    with pytest.raises(KeyboardInterrupt):
        local._write_private_report(output, {"status": "synthetic"})
    assert not output.exists()
    assert not list(tmp_path.glob(".preflight-*"))


def test_source_preflight_requires_active_generation_profile(tmp_path, monkeypatch):
    root, config = _root(tmp_path)
    output = tmp_path / "source-preflight.json"
    connection = _Connection(incomplete=1)
    set_config = _patch_preflight(monkeypatch, connection)
    set_config(config)

    with pytest.raises(local.LocalError, match="source_removal_rebuild_incomplete"):
        local.inspect_source(_args(root, output))

    query, parameters = next(
        (statement, parameters)
        for statement, parameters in connection.statements
        if "bounded_removals" in statement
    )
    assert "active_generation_profile_id" in query
    assert "active_generation_profile_id=%s" in query
    assert parameters == ("local", embedding_eval.PROFILE)
    assert not output.exists()


@pytest.mark.parametrize(
    "connection,code",
    [
        (_Connection(pending=1), "source_removal_task_pending"),
        (_Connection(incomplete=1), "source_removal_rebuild_incomplete"),
        (_Connection(stale=1), "source_removal_stale_version"),
        (_Connection(bad_tasks=1), "source_removal_binding_mismatch"),
        (_Connection(total=10_001), "source_removal_preflight_limit"),
        (_Connection(clients=(1, 0)), "source_database_clients_present"),
        (_Connection(clients=(0, 1)), "source_database_clients_present"),
    ],
)
def test_inspect_source_blocks_pending_removals_and_other_clients(
    tmp_path, monkeypatch, connection, code
):
    root, config = _root(tmp_path)
    output = tmp_path / "source-preflight.json"
    set_config = _patch_preflight(monkeypatch, connection)
    set_config(config)

    with pytest.raises(local.LocalError, match=code):
        local.inspect_source(_args(root, output))
    assert not output.exists()


@pytest.mark.parametrize(
    "operations,issues,code",
    [
        ([{"state": "unknown"}], [], "source_billing_operation_unresolved"),
        ([{"state": "dispatching"}], [], "source_billing_operation_unresolved"),
        ([], [{"code": "ledger_totals_mismatch"}], "source_billing_or_privacy_ledger_invalid"),
    ],
)
def test_inspect_source_blocks_unresolved_billing_and_ledger_issues(
    tmp_path, monkeypatch, operations, issues, code
):
    root, config = _root(tmp_path)
    output = tmp_path / "source-preflight.json"
    connection = _Connection()
    set_config = _patch_preflight(monkeypatch, connection)
    set_config(config)
    monkeypatch.setattr(
        recovery_audit,
        "capture",
        lambda conn, owner_id: {"sha256": HASH, "tables": {"operations": operations}},
    )
    monkeypatch.setattr(recovery_audit, "_ledger_checks", lambda tables: issues)

    with pytest.raises(local.LocalError, match=code):
        local.inspect_source(_args(root, output))
    assert not output.exists()


def test_inspect_source_refuses_output_inside_source_root(tmp_path):
    root, _ = _root(tmp_path)
    output = root / "report.json"
    with pytest.raises(local.LocalError, match="preflight_output_must_be_outside_source"):
        local.inspect_source(_args(root, output))


@pytest.mark.parametrize(
    "command",
    ["python -I -B -m vka_api.main", "python -I -B -m vka_worker.main --sources"],
)
def test_source_runtime_probe_rejects_live_api_or_worker(monkeypatch, tmp_path, command):
    class ProbeSocket:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def bind(self, address):
            pass

    monkeypatch.setattr(local.socket, "socket", ProbeSocket)
    monkeypatch.setattr(local, "_source_socket_clean", lambda spec: None)
    monkeypatch.setattr(
        local.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0, stdout=f"{os.getuid()} {command}\n".encode(), stderr=b""
        ),
    )
    spec = {"root": str(tmp_path / "source")}

    with pytest.raises(local.LocalError, match="source_runtime_not_stopped"):
        local.assert_source_runtime_stopped(spec, 8000)


def test_source_runtime_probe_refuses_unparseable_owned_process_list(monkeypatch, tmp_path):
    class ProbeSocket:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def bind(self, address):
            pass

    monkeypatch.setattr(local.socket, "socket", ProbeSocket)
    monkeypatch.setattr(local, "_source_socket_clean", lambda spec: None)
    malformed = f"{os.getuid()} python -m vka_api.main -c 'unterminated quote\n"
    monkeypatch.setattr(
        local.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0, stdout=malformed.encode(), stderr=b""
        ),
    )

    with pytest.raises(local.LocalError, match="source_runtime_state_unverified"):
        local.assert_source_runtime_stopped({"root": str(tmp_path / "source")}, 8000)


@pytest.mark.parametrize(
    "command",
    [
        "python -c 'print(\"vka_api.main O'Brien\")",
        "notpython -m vka_api.main -c 'unterminated quote",
    ],
)
def test_source_runtime_probe_ignores_unrelated_unparseable_process(
    monkeypatch, tmp_path, command
):
    class ProbeSocket:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def bind(self, address):
            pass

    monkeypatch.setattr(local.socket, "socket", ProbeSocket)
    monkeypatch.setattr(local, "_source_socket_clean", lambda spec: None)
    unrelated = f"{os.getuid()} {command}\n"
    monkeypatch.setattr(
        local.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0, stdout=unrelated.encode(), stderr=b""
        ),
    )

    local.assert_source_runtime_stopped({"root": str(tmp_path / "source")}, 8000)


def test_source_runtime_probe_ignores_service_text_after_script_arguments(monkeypatch, tmp_path):
    class ProbeSocket:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def bind(self, address):
            pass

    monkeypatch.setattr(local.socket, "socket", ProbeSocket)
    monkeypatch.setattr(local, "_source_socket_clean", lambda spec: None)
    command = "python worker.py -- -m vka_api.main"
    monkeypatch.setattr(
        local.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0, stdout=f"{os.getuid()} {command}\n".encode(), stderr=b""
        ),
    )

    local.assert_source_runtime_stopped({"root": str(tmp_path / "source")}, 8000)


def test_inspect_source_cli_requires_explicit_preflight_flag():
    with pytest.raises(SystemExit):
        local.main(
            ["inspect-source", "--source-root", "/tmp/source", "--output", "/tmp/report.json"]
        )


def test_source_preflight_snapshot_uses_read_only_repeatable_read(monkeypatch):
    monkeypatch.setattr(
        schema_upgrade,
        "verify_source_database",
        lambda conn: {
            "postgres_major": 17,
            "vector_version": "0.8.6",
            "migrations": schema_upgrade.load_source_profile()["migrations"],
        },
    )
    monkeypatch.setattr(
        recovery_audit,
        "capture",
        lambda conn, owner_id: {"sha256": HASH, "tables": {"operations": []}},
    )
    monkeypatch.setattr(recovery_audit, "_ledger_checks", lambda tables: [])
    connection = _Connection(clients=(0, 0))
    local._source_preflight_snapshot(connection, "123456789", read_only=True)

    assert connection.statements[0][0] == (
        "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
    )


def test_migration_comparison_detail_hashes_are_keyed_before_persistence():
    details = [
        {
            "kind": "table",
            "schema": "vka_chat",
            "name": "messages",
            "source_sha256": "a" * 64,
            "target_sha256": None,
            "source_rows": 1,
            "target_rows": 0,
        }
    ]
    key = b"synthetic migration privacy key"

    safe = local._migration_privacy_safe_differences(details, key)

    assert safe == [
        {
            "kind": "table",
            "schema": "vka_chat",
            "name": "messages",
            "source_hmac_sha256": local._migration_hmac(
                "a" * 64, key, b"vka-migration-difference-value-v1\0"
            ),
            "target_hmac_sha256": None,
            "source_rows": 1,
            "target_rows": 0,
        }
    ]
    assert "source_sha256" not in safe[0]
    assert "target_sha256" not in safe[0]


def test_b3_timestamp_order_rejects_equal_and_accepts_later():
    created_at = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)

    with pytest.raises(local.LocalError, match="privacy_cleanup_binding_mismatch"):
        local._require_timestamp_after(
            created_at.isoformat(), created_at, "privacy_cleanup_binding_mismatch"
        )

    later = created_at + timedelta(microseconds=1)
    assert (
        local._require_timestamp_after(
            later.isoformat(), created_at, "privacy_cleanup_binding_mismatch"
        )
        == later
    )


def test_prepare_cleanup_emits_bound_private_projection(tmp_path, monkeypatch):
    from vka_core.migration_binding import validate_privacy_projection

    root, config = _root(tmp_path)
    source = {
        "root": str(root),
        "device": root.stat().st_dev,
        "inode": root.stat().st_ino,
        "system_id": "123456789",
        "local_config_sha256": local.hashlib.sha256((root / "local.json").read_bytes()).hexdigest(),
    }
    spec = {
        "root": str(root),
        "pgdata": str(root / "pgdata"),
        "socket_dir": str(root / "socket"),
        "pg_bin": config["pg_bin"],
        "system_id": "123456789",
    }
    fake_inputs = {
        "paths": [tmp_path / "preflight.json", tmp_path / "manifest.json", tmp_path / "dump"],
        "preflight_bytes": b"preflight",
        "manifest_sha256": "b" * 64,
        "dump_digest": {"sha256": "c" * 64, "bytes": 12},
        "profile_sha256": "d" * 64,
    }
    for path in fake_inputs["paths"]:
        path.touch(mode=0o600)
    manifest_snapshot_at = local.datetime(2020, 1, 1, tzinfo=local.timezone.utc)
    monkeypatch.setattr(local, "_source_backup_inputs", lambda args: fake_inputs)
    monkeypatch.setattr(
        local,
        "_source_binding_identity",
        lambda ignored: (root.stat(), "e" * 64, config, spec, source),
    )
    monkeypatch.setattr(
        local, "_validate_source_backup_inputs", lambda inputs, identity: manifest_snapshot_at
    )
    monkeypatch.setattr(local, "assert_source_runtime_stopped", lambda *args: None)
    monkeypatch.setattr(local, "_validate_source_unchanged", lambda *args: None)

    connections = []

    class Connection:
        def __init__(self):
            self.client_checks = 0

        def execute(self, statement):
            assert "pg_stat_activity" in statement
            self.client_checks += 1
            return SimpleNamespace(fetchone=lambda: (0,))

    @contextlib.contextmanager
    def source_database(ignored_spec, ignored_config):
        conn = Connection()
        connections.append(conn)
        yield conn

    monkeypatch.setattr(local, "source_database", source_database)

    def source_preflight(conn, system_id, *, read_only):
        assert read_only is True
        assert conn.execute("SELECT count(*) FROM pg_stat_activity").fetchone()[0] == 0
        return None, None

    monkeypatch.setattr(local, "_source_preflight_snapshot", source_preflight)
    monkeypatch.setattr(
        local,
        "_source_privacy_records",
        lambda conn: ("123e4567-e89b-12d3-a456-426614174000", []),
    )
    output = tmp_path / "privacy-prep.json"
    args = SimpleNamespace(
        source_root=root,
        output=output,
        preflight_report=fake_inputs["paths"][0],
        manifest=fake_inputs["paths"][1],
        dump=fake_inputs["paths"][2],
        privacy_projection=None,
        cleanup_file=None,
        prepare_cleanup=True,
        bind_backup=False,
        preflight=False,
    )

    result = local.inspect_source(args)

    raw = output.read_bytes()
    assert result == {"status": "privacy_cleanup_prepared", "report": str(output)}
    assert connections[0].client_checks == 2
    assert output.stat().st_mode & 0o777 == 0o600
    checked = validate_privacy_projection(
        raw,
        [],
        {
            "source": source,
            "profile_sha256": fake_inputs["profile_sha256"],
            "preflight_report_sha256": local.hashlib.sha256(b"preflight").hexdigest(),
            "backup_manifest_sha256": fake_inputs["manifest_sha256"],
            "backup_dump_sha256": fake_inputs["dump_digest"]["sha256"],
        },
    )
    assert checked["privacy_projection_sha256"] == local.hashlib.sha256(b"[]").hexdigest()


def test_prepare_cleanup_rejects_in_root_inputs_before_read(tmp_path, monkeypatch):
    root, _ = _root(tmp_path)
    monkeypatch.setattr(
        local,
        "read_private",
        lambda *args, **kwargs: pytest.fail("must reject path before reading"),
    )
    args = SimpleNamespace(
        source_root=root,
        output=tmp_path / "privacy-prep.json",
        preflight_report=root / "preflight.json",
        manifest=tmp_path / "manifest.json",
        dump=tmp_path / "dump",
        privacy_projection=None,
        cleanup_file=None,
    )

    with pytest.raises(local.LocalError, match="source_binding_files_must_be_outside_source"):
        local.prepare_source_cleanup(args)


def test_bind_backup_revalidates_prep_projection_and_emits_binding(tmp_path, monkeypatch):
    root, config = _root(tmp_path)
    source = {
        "root": str(root),
        "device": root.stat().st_dev,
        "inode": root.stat().st_ino,
        "system_id": "123456789",
        "local_config_sha256": local.hashlib.sha256((root / "local.json").read_bytes()).hexdigest(),
    }
    spec = {
        "root": str(root),
        "pgdata": str(root / "pgdata"),
        "socket_dir": str(root / "socket"),
        "pg_bin": config["pg_bin"],
        "system_id": "123456789",
    }
    paths = [tmp_path / "preflight.json", tmp_path / "manifest.json", tmp_path / "dump"]
    for path in paths:
        path.touch(mode=0o600)
    manifest_inventory = {
        "vka_vector.synthetic": {"rows": 0, "sha256": "a" * 64},
        "__catalog__": {"sha256": "f" * 64},
    }
    binding_events = []
    inputs = {
        "paths": paths,
        "preflight_bytes": b"preflight",
        "manifest_bytes": b"manifest",
        "manifest_sha256": "b" * 64,
        "dump_digest": {"sha256": "c" * 64, "bytes": 12},
        "profile_sha256": "d" * 64,
        "manifest": {
            "created_at": "2020-01-01T00:00:00+00:00",
            "snapshot_at": "2020-01-01T00:00:00+00:00",
            "inventory": manifest_inventory,
        },
        "validated_manifest": {"package_version": "0.37.0"},
    }
    monkeypatch.setattr(local, "_source_backup_inputs", lambda args: inputs)
    monkeypatch.setattr(
        local,
        "_source_binding_identity",
        lambda ignored: (
            root.stat(),
            source["local_config_sha256"],
            config,
            spec,
            source,
        ),
    )
    monkeypatch.setattr(
        local,
        "_validate_source_backup_inputs",
        lambda ignored_inputs, ignored_source: datetime(2020, 1, 1, tzinfo=timezone.utc),
    )
    monkeypatch.setattr(local, "assert_source_runtime_stopped", lambda *args: None)
    monkeypatch.setattr(local, "_validate_source_unchanged", lambda *args: None)
    monkeypatch.setattr(
        local,
        "_lock_source_backup_tables",
        lambda conn, inventory: binding_events.append("locks"),
    )
    monkeypatch.setattr(
        local,
        "_source_preflight_snapshot",
        lambda conn, system_id, **kwargs: (
            binding_events.append("snapshot") or (None, {"sha256": "e" * 64})
        ),
    )
    monkeypatch.setattr(
        local,
        "inventory",
        lambda conn, lock, catalog_state_locked=False: (
            binding_events.append("inventory")
            or manifest_inventory
            if not lock and catalog_state_locked
            else pytest.fail("locks must be acquired before snapshot")
        ),
    )
    monkeypatch.setattr(local, "_source_removal_rows", lambda conn: [])
    monkeypatch.setattr(
        local,
        "_source_privacy_records",
        lambda conn: ("123e4567-e89b-12d3-a456-426614174000", []),
    )

    binding_connections = []

    @contextlib.contextmanager
    def source_database(ignored_spec, ignored_config, *, stop_while_locked=False):
        assert stop_while_locked is True
        class Connection:
            info = SimpleNamespace(dsn="synthetic-source-dsn")

            def execute(self, statement, params=None):
                if "SET TRANSACTION" in statement:
                    event = "transaction"
                    value = 0
                elif "SELECT pg_backend_pid()" in statement:
                    event = "pid"
                    value = 123
                else:
                    event = "clients"
                    value = 0
                binding_events.append(event)
                return SimpleNamespace(fetchone=lambda: (value,))

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        lock_connection = Connection()
        binding_connections.append(Connection())
        yield lock_connection
        binding_events.append("stop_while_locked")

    monkeypatch.setattr(local, "source_database", source_database)
    monkeypatch.setattr(local, "make_conninfo", lambda dsn, **kwargs: dsn)
    monkeypatch.setattr(local.psycopg, "connect", lambda dsn: binding_connections[0])
    prep_report = {
        "format": "vka-privacy-cleanup-prep-v1",
        "status": "privacy_cleanup_prepared",
        "checked_at": (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),
        "source": source,
        "profile_sha256": inputs["profile_sha256"],
        "preflight_report_sha256": local.hashlib.sha256(b"preflight").hexdigest(),
        "backup_manifest_sha256": inputs["manifest_sha256"],
        "backup_dump_sha256": inputs["dump_digest"]["sha256"],
        "privacy_manifests": [],
        "privacy_projection_sha256": local.hashlib.sha256(b"[]").hexdigest(),
    }
    privacy_path = tmp_path / "privacy-prep.json"
    privacy_path.write_text(json.dumps(prep_report), encoding="utf-8")
    os.chmod(privacy_path, 0o600)
    output = tmp_path / "binding.json"
    args = SimpleNamespace(
        source_root=root,
        output=output,
        preflight_report=paths[0],
        manifest=paths[1],
        dump=paths[2],
        privacy_projection=privacy_path,
        cleanup_file=None,
        prepare_cleanup=False,
        bind_backup=True,
        preflight=False,
    )

    result = local.inspect_source(args)

    report = json.loads(output.read_text(encoding="utf-8"))
    assert result == {"status": "source_backup_bound", "report": str(output)}
    assert report["privacy_projection"] == {
        "report_sha256": local.hashlib.sha256(privacy_path.read_bytes()).hexdigest(),
        "projection_sha256": local.hashlib.sha256(b"[]").hexdigest(),
        "topic_count": 0,
    }
    assert report["backup_cleanup"]["status"] == "not_required"
    assert binding_events.index("transaction") < binding_events.index("locks")
    assert binding_events.index("locks") < binding_events.index("snapshot")
    assert binding_events.index("snapshot") < binding_events.index("inventory")
    assert binding_events.index("clients") < binding_events.index("stop_while_locked")

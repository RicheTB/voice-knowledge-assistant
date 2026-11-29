"""DEV024 author regressions: synthetic storage/processes, real CLI/file/lock code.

No cluster, service, signal delivery or historical DEV015 probe runs here. The
strict catalog double represents database observations, not migration execution.
"""

import copy
import hashlib
import importlib.util
import json
import os
import stat
from contextlib import contextmanager, nullcontext
from importlib.resources import files
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from vka_core import privacy_cli
from vka_core.billing import BillingRepository
from vka_core.chat_store import ChatRepository
from vka_core.config import load_settings
from vka_core.privacy import PrivacyRepository, canonical_hash
from vka_core.queue import QueueRepository
from vka_core.vector_store import VectorRepository

SPEC = importlib.util.spec_from_file_location(
    "author_local_delivery", Path(__file__).resolve().parents[1] / "scripts/local_mvp.py"
)
local = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(local)

# Frozen delivery contract, deliberately independent of the implementation tuple.
SCHEMAS = (
    "vka_billing",
    "vka_chat",
    "vka_privacy",
    "vka_queue",
    "vka_research",
    "vka_source",
    "vka_vector",
)
NEW_TABLES = (
    "vka_privacy.instance",
    "vka_privacy.topic_purges",
    "vka_chat.knowledge_proposals",
    "vka_research.policies",
    "vka_research.runs",
)
COMMANDS = ("replay-deletion", "export-deletion", "deletion-receipt")
KEY = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
INSTANCE = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


@pytest.fixture(autouse=True)
def offline_only(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("offline author test attempted a process, database or signal boundary")

    monkeypatch.setattr(local.subprocess, "Popen", forbidden)
    monkeypatch.setattr(local.psycopg, "connect", forbidden)
    monkeypatch.setattr(local.signal, "signal", forbidden)
    monkeypatch.setattr(local.os, "kill", forbidden)
    monkeypatch.setattr(local, "run_command", forbidden)
    monkeypatch.setattr(local, "database", forbidden)
    monkeypatch.setattr(local, "create_root", forbidden)
    # Exercise argument dispatch without installing even synthetic signal handlers.
    monkeypatch.setattr(local, "cancellation_signals", nullcontext)
    monkeypatch.setattr(local.os, "umask", lambda value: 0o077)


def rendered(statement):
    return statement if isinstance(statement, str) else statement.as_string(None)


class Rows:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return list(self.rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None


class CatalogConnection:
    """Small fail-closed relational fixture; unexpected SQL is a test failure."""

    def __init__(self, schemas=SCHEMAS):
        self.schemas = schemas
        self.tables = {
            "vka_billing.reservations": ['{"state": "unknown", "reserved": 17}'],
            "vka_chat.messages": [],
            "vka_chat.knowledge_proposals": ['{"quote": "合成原文证据", "status": "pending"}'],
            "vka_privacy.instance": [json.dumps({"instance_id": INSTANCE})],
            "vka_privacy.topic_purges": [json.dumps({"request_key": KEY})],
            "vka_queue.tasks": [],
            "vka_research.policies": ['{"enabled": false, "urls": ["synthetic"]}'],
            "vka_research.runs": ['{"reason": "budget_exhausted"}'],
            "vka_source.artifacts": [],
            "vka_vector.scopes": ['{"privacy_purged": true}'],
        }
        self.sequences = {"vka_queue.event_sequence": (42, True)}
        self.events = []
        self.stable = False

    def execute(self, statement, params=None):
        query = rendered(statement)
        self.events.append(query)
        if query == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ":
            self.stable = True
            return Rows([])
        if "FROM pg_namespace" in query:
            return Rows([(name,) for name in self.schemas])
        if "FROM pg_class" in query:
            assert params == (list(SCHEMAS),), "schema selection lost a delivery schema"
            objects = self.sequences if "c.relkind='S'" in query else self.tables
            return Rows([tuple(name.split(".")) for name in sorted(objects)])
        if query.startswith("LOCK TABLE "):
            assert query.endswith(" IN SHARE MODE")
            for name in self.tables:
                assert '"' + name.replace(".", '"."') + '"' in query
            return Rows([])
        if query.startswith("SELECT last_value,is_called FROM "):
            name = query.split(" FROM ")[1].replace('"', "")
            return Rows([self.sequences[name]])
        pytest.fail("unexpected catalog SQL: " + query)

    @contextmanager
    def cursor(self, *, name):
        assert name.startswith("inventory_")
        connection = self

        class Cursor:
            def execute(self, statement):
                query = rendered(statement)
                assert query.startswith("SELECT to_jsonb(t)::text FROM ")
                assert query.endswith('ORDER BY to_jsonb(t)::text COLLATE "C"')
                self.table = query.split(" FROM ")[1].split(" t ")[0].replace('"', "")
                connection.events.append("scan:" + self.table)

            def __iter__(self):
                return iter((row,) for row in sorted(connection.tables[self.table]))

        yield Cursor()


@pytest.fixture
def catalog(monkeypatch):
    marker = {"synthetic_catalog": "same for all content variants"}
    monkeypatch.setattr(
        local,
        "schema_state",
        lambda conn, *, catalog_state_locked=False: marker,
    )
    return CatalogConnection()


@pytest.mark.parametrize("missing", SCHEMAS)
def test_inventory_rejects_each_missing_schema_before_any_table_scan(catalog, missing):
    catalog.schemas = tuple(name for name in SCHEMAS if name != missing)
    with pytest.raises(local.LocalError, match="^project_schema_mismatch$"):
        local.inventory(catalog, lock=True)
    assert len(catalog.events) == 1


@pytest.mark.parametrize("extra", ["vka_future", "vka_research_extra", "vka_privacy_extra"])
@pytest.mark.parametrize("replace", [False, True])
def test_inventory_rejects_new_schema_even_when_total_count_is_seven(catalog, extra, replace):
    catalog.schemas = tuple(sorted((*SCHEMAS[1 if replace else 0 :], extra)))
    with pytest.raises(local.LocalError, match="^project_schema_mismatch$"):
        local.inventory(catalog)
    assert len(catalog.events) == 1


@pytest.mark.parametrize("lock", [False, True])
def test_inventory_covers_each_privacy_research_table_and_sequences(catalog, lock):
    # A future table within a known schema must be scanned without a code allowlist.
    catalog.tables["vka_research.future_table"] = ['{"中文": "值"}']
    result = local.inventory(catalog, lock=lock)
    assert local.SCHEMAS == SCHEMAS and local.FORMAT == 3
    assert set(result) == set(catalog.tables) | set(catalog.sequences) | {"__catalog__"}
    for table in (*NEW_TABLES, "vka_research.future_table"):
        assert result[table]["rows"] == 1
        raw = catalog.tables[table][0].encode("utf-8")
        assert (
            result[table]["sha256"] == hashlib.sha256(len(raw).to_bytes(8, "big") + raw).hexdigest()
        )
    assert result["vka_chat.messages"] == {"rows": 0, "sha256": hashlib.sha256(b"").hexdigest()}
    assert result["vka_queue.event_sequence"] == {"sequence": [42, True]}
    assert result["__catalog__"] == {"synthetic_catalog": "same for all content variants"}
    locks = [i for i, event in enumerate(catalog.events) if event.startswith("LOCK TABLE ")]
    scans = [i for i, event in enumerate(catalog.events) if event.startswith("scan:")]
    assert len(locks) == int(lock)
    if lock:
        assert locks[0] < min(scans)


@pytest.mark.parametrize("table", NEW_TABLES)
@pytest.mark.parametrize("change", ["content", "missing-row", "extra-row"])
def test_restore_rejects_privacy_research_drift_with_unchanged_catalog(
    catalog, monkeypatch, table, change
):
    meta = {"migrations": {"current": True}, "inventory": local.inventory(catalog)}

    def migrations(conn):
        assert conn.stable, "restore facts must be checked in a stable snapshot"
        return {"current": True}

    monkeypatch.setattr(local, "verify_migrations", migrations)
    local.verify_restored(catalog, meta)
    catalog.stable = False
    if change == "content":
        catalog.tables[table] = ['{"changed": "same row count"}']
    elif change == "missing-row":
        catalog.tables[table] = []
    else:
        catalog.tables[table].append('{"extra": true}')
    with pytest.raises(local.LocalError, match="^restored_facts_mismatch$"):
        local.verify_restored(catalog, meta)


def test_inventory_empty_tables_rejected_and_row_framing_is_unambiguous(catalog):
    catalog.tables["vka_privacy.instance"] = ["ab", "c"]
    before = local.inventory(catalog)
    catalog.tables["vka_privacy.instance"] = ["a", "bc"]
    assert local.inventory(catalog)["vka_privacy.instance"] != before["vka_privacy.instance"]
    catalog.tables.clear()
    with pytest.raises(local.LocalError, match="^project_tables_missing$"):
        local.inventory(catalog)


class MigrationConnection:
    def __init__(self):
        self.applied = {
            schema: {
                path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                for path in files("vka_core").joinpath(folder).iterdir()
                if path.name.endswith(".sql")
            }
            for schema, folder in {
                "vka_queue": "sql",
                "vka_vector": "vector_sql",
                "vka_chat": "chat_sql",
                "vka_billing": "billing_sql",
            }.items()
        }
        self.vector = ("0.8.6",)

    def execute(self, statement):
        query = rendered(statement)
        if query == "SELECT extversion FROM pg_extension WHERE extname='vector'":
            return Rows([self.vector] if self.vector else [])
        for schema, versions in self.applied.items():
            if query == f'SELECT version,checksum FROM "{schema}".migrations':
                return Rows(list(versions.items()))
        pytest.fail("unexpected migration verification SQL: " + query)


def test_migration_verification_binds_current_research_privacy_and_chat_resources():
    conn = MigrationConnection()
    assert "006_automatic_research.sql" in conn.applied["vka_queue"]
    assert "007_partial_answer_research_opt_in.sql" in conn.applied["vka_queue"]
    assert "006_persistent_relations.sql" in conn.applied["vka_vector"]
    assert "002_chat_events.sql" in conn.applied["vka_chat"]
    assert "003_chat_partial_answer_events.sql" in conn.applied["vka_chat"]
    assert local.verify_migrations(conn) == conn.applied


@pytest.mark.parametrize("schema", ["vka_queue", "vka_vector", "vka_chat", "vka_billing"])
@pytest.mark.parametrize("drift", ["missing-latest", "wrong-checksum", "unknown-version"])
def test_migration_verification_rejects_missing_changed_and_future_versions(schema, drift):
    conn = MigrationConnection()
    latest = max(conn.applied[schema])
    if drift == "missing-latest":
        del conn.applied[schema][latest]
    elif drift == "wrong-checksum":
        conn.applied[schema][latest] = "0" * 64
    else:
        conn.applied[schema]["999_unrecognized.sql"] = "0" * 64
    with pytest.raises(local.LocalError, match="^migration_version_mismatch$"):
        local.verify_migrations(conn)


@pytest.mark.parametrize("extension", [None, ("0.8.5",), ("0.9.0",)])
def test_missing_or_different_vector_extension_is_not_adopted(extension):
    conn = MigrationConnection()
    conn.vector = extension
    with pytest.raises(local.LocalError, match="^vector_extension_mismatch$"):
        local.verify_migrations(conn)


def assert_locked(root):
    with pytest.raises(local.LocalError, match="^stack_is_busy$"):
        with local.locked(root):
            pytest.fail("lifecycle lock was released too soon")


@pytest.fixture
def harness(tmp_path, monkeypatch):
    root = tmp_path.resolve() / "owned"
    root.mkdir(mode=0o700)
    config = dict(
        format=3,
        uid=os.getuid(),
        root=str(root),
        pg_bin=str(root / "pg-bin"),
        redis_bin=str(root / "redis-bin"),
        web_dist=str(root / "web"),
        model_root=str(root / "model"),
        assets=str(root / "assets"),
        api_port=8042,
        system_id="123456",
        restore_hold=True,
        ready=True,
        pg_config={},
        prerequisites={"synthetic": "pinned"},
    )
    local.write_new(root / "local.json", config)
    manifest = dict(
        schema_version=1,
        instance_id=INSTANCE,
        owner_id="local",
        topic_id="topic-original",
        key=KEY,
        purged_at="2026-11-06T00:00:00+00:00",
    )
    manifest["manifest_sha256"] = canonical_hash(manifest)
    local.write_new(root / "manifest.json", manifest)
    # Synthetic traps only; no personal/project .env or credential file is read.
    (tmp_path / ".env").write_text("VKA_DATABASE_URL=dotenv-trap\nUNKNOWN_TRAP=fail\n")
    (root / "text-model.json").write_text('{"api_key":"synthetic-file-secret"}')
    (root / "api-token").write_text("synthetic-token-secret")
    read_private = local.read_private

    def read_public_operator_state(path, *args, **kwargs):
        assert Path(path).name not in {"text-model.json", "api-token", ".env"}, (
            "privacy command must not read service credentials"
        )
        return read_private(path, *args, **kwargs)

    monkeypatch.setattr(local, "read_private", read_public_operator_state)
    monkeypatch.setattr(
        os,
        "environ",
        {
            "VKA_DATABASE_URL": "ambient-dsn-secret",
            "VKA_API_OWNER_ID": "foreign-owner",
            "PGSERVICE": "ambient-pg-secret",
            "OPENAI_API_KEY": "synthetic-provider-secret",
            "HTTPS_PROXY": "synthetic-proxy-secret",
            "PYTHONPATH": "synthetic-python-secret",
            "HOME": "synthetic-home-secret",
        },
    )
    h = SimpleNamespace(
        root=root, config=config, manifest=manifest, events=[], active=False, stage=None, calls=[]
    )
    h.repo = Mock(spec=PrivacyRepository)
    receipt = {"key": KEY, "topic_id": "topic-original", "state": "purged"}
    h.repo.replay.return_value = receipt
    h.repo.manifest.return_value = manifest
    h.repo.get_purge.return_value = receipt
    h.factory = Mock(return_value=h.repo)
    monkeypatch.setattr(privacy_cli, "PrivacyRepository", h.factory)
    h.settings = Mock(wraps=load_settings)
    monkeypatch.setattr(privacy_cli, "load_settings", h.settings)

    def artifact(c):
        assert_locked(root)
        h.events.append("artifacts")
        return {} if h.stage == "artifacts" else c["prerequisites"]

    @contextmanager
    def database(c, **kwargs):
        assert_locked(root)
        h.events.append("database-enter")
        assert not h.active
        h.active = True
        try:
            yield "123456"
        finally:
            assert_locked(root)
            h.active = False
            h.events.append("database-exit")

    @contextmanager
    def connect(path):
        assert path == root and h.active
        assert_locked(root)
        h.events.append("connect")
        yield h
        h.events.append("disconnect")

    def verify(conn):
        assert conn is h and h.active
        assert_locked(root)
        h.events.append("migrations")
        if h.stage == "migrations":
            raise local.LocalError("migration_version_mismatch")

    def run(argv, *, env, timeout):
        assert_locked(root)
        assert h.active and h.events[-1] == "disconnect"
        h.events.append("privacy-cli")
        h.calls.append((argv, env, timeout))
        if h.stage == "transport":
            raise OSError("synthetic-provider-secret")
        # A process boundary double: execute the *real* privacy parser, loader,
        # filesystem protection and dispatch with exactly the supplied child env.
        with monkeypatch.context() as child:
            child.setattr(os, "environ", dict(env))
            code = privacy_cli.main(argv[4:])
        if code:
            raise local.LocalError("owned_command_failed")
        return b""

    monkeypatch.setattr(local, "artifact_state", artifact)
    monkeypatch.setattr(local, "database", database)
    monkeypatch.setattr(local, "connect", connect)
    monkeypatch.setattr(local, "verify_migrations", verify)
    monkeypatch.setattr(local, "run_command", run)
    h.database = database
    return h


def arguments(h, command, output="result.json"):
    return SimpleNamespace(
        command=command,
        root=h.root,
        output=h.root / output,
        manifest=h.root / "manifest.json",
        confirm_instance_id=INSTANCE,
        confirm_topic_id="topic-original",
        acknowledge_stopped_restore=True,
        topic_id="topic-original",
        key=KEY,
    )


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("hold", [False, True])
def test_privacy_operations_hold_lock_use_fixed_owner_and_isolated_cli(harness, command, hold):
    h = harness
    h.config["restore_hold"] = hold
    local.update_config(h.root, h.config)
    original = (h.root / "local.json").read_bytes()
    args = arguments(h, command)
    if command == "replay-deletion" and not hold:
        with pytest.raises(local.LocalError, match="^restored_hold_required$"):
            local.privacy_operation(args)
        assert h.events == [] and h.calls == []
    else:
        result = local.privacy_operation(args)
        assert result["restore_hold"] is hold
        assert result["external_reconciliation_required"] is True
        assert h.events == [
            "artifacts",
            "database-enter",
            "connect",
            "migrations",
            "disconnect",
            "privacy-cli",
            "database-exit",
        ]
        argv, env, timeout = h.calls[0]
        assert argv[:5] == [
            local.sys.executable,
            "-I",
            "-m",
            "vka_core.privacy_cli",
            "--no-env-file",
        ]
        assert timeout == 300
        assert env == {
            "PATH": "/usr/bin:/bin",
            "LC_ALL": "C",
            "LANG": "C",
            "TZ": "UTC",
            "VKA_DATABASE_URL": local.dsn(h.root),
        }
        h.settings.assert_called_once_with(env_file=None)
        h.factory.assert_called_once_with(local.dsn(h.root))
        if command == "replay-deletion":
            h.repo.replay.assert_called_once_with(
                "local", h.manifest, INSTANCE, "topic-original", True
            )
        elif command == "export-deletion":
            h.repo.manifest.assert_called_once_with("local", "topic-original")
        else:
            h.repo.get_purge.assert_called_once_with("local", "topic-original", KEY)
        assert len(h.repo.mock_calls) == 1
        assert stat.S_IMODE(args.output.stat().st_mode) == 0o600
    assert (h.root / "local.json").read_bytes() == original
    with local.locked(h.root):
        pass


@pytest.mark.parametrize("command", COMMANDS)
def test_busy_root_refuses_before_config_assets_or_database(harness, command, monkeypatch):
    h = harness
    monkeypatch.setattr(
        local, "config", lambda root: pytest.fail("read config without exclusive lock")
    )
    with local.locked(h.root), pytest.raises(local.LocalError, match="^stack_is_busy$"):
        local.privacy_operation(arguments(h, command))
    assert h.events == [] and h.calls == []


def test_replay_boolean_ack_checked_even_when_bypassing_parser(harness):
    args = arguments(harness, "replay-deletion")
    args.acknowledge_stopped_restore = False
    with pytest.raises(local.LocalError, match="^stopped_restore_confirmation_required$"):
        local.privacy_operation(args)
    assert harness.events == []


@pytest.mark.parametrize(
    "missing",
    [
        "--manifest",
        "--confirm-instance-id",
        "--confirm-topic-id",
        "--acknowledge-stopped-restore",
    ],
)
def test_local_parser_requires_all_replay_confirmations(harness, missing):
    h = harness
    argv = ["replay-deletion", "--root", str(h.root), "--output", str(h.root / "out")]
    for flag, value in [
        ("--manifest", str(h.root / "manifest.json")),
        ("--confirm-instance-id", INSTANCE),
        ("--confirm-topic-id", "topic-original"),
        ("--acknowledge-stopped-restore", None),
    ]:
        if flag != missing:
            argv.extend([flag] if value is None else [flag, value])
    with pytest.raises(SystemExit) as error:
        local.main(argv)
    assert error.value.code == 2
    assert h.events == []


@pytest.mark.parametrize("command", COMMANDS)
def test_local_parser_has_no_owner_override(harness, command):
    h = harness
    argv = [command, "--root", str(h.root), "--output", str(h.root / "out")]
    if command == "replay-deletion":
        argv += [
            "--manifest",
            str(h.root / "manifest.json"),
            "--confirm-instance-id",
            INSTANCE,
            "--confirm-topic-id",
            "topic-original",
            "--acknowledge-stopped-restore",
        ]
    else:
        argv += ["--topic-id", "topic-original"]
        if command == "deletion-receipt":
            argv += ["--key", KEY]
    with pytest.raises(SystemExit) as error:
        local.main(argv + ["--owner-id", "foreign-owner"])
    assert error.value.code == 2 and h.events == []


@pytest.mark.parametrize("field", ["confirm_instance_id", "confirm_topic_id"])
def test_wrong_confirmation_reaches_real_repository_validation_without_rewrite(harness, field):
    h = harness
    # Invoke real validation, with database access still globally forbidden.
    h.repo.replay.side_effect = lambda *args: PrivacyRepository("unused-offline").replay(*args)
    args = arguments(h, "replay-deletion")
    setattr(args, field, "wrong-confirmation")
    with pytest.raises(local.LocalError, match="^privacy_outcome_unknown_check_original_receipt$"):
        local.privacy_operation(args)
    assert len(h.repo.mock_calls) == 1 and len(h.calls) == 1
    assert h.events[-1] == "database-exit" and not args.output.exists()
    assert local.config(h.root)["restore_hold"] is True


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("stage", ["artifacts", "migrations"])
def test_validation_failure_prevents_privacy_dispatch(harness, command, stage):
    h = harness
    h.stage = stage
    code = "runtime_artifacts_changed" if stage == "artifacts" else "migration_version_mismatch"
    with pytest.raises(local.LocalError, match="^" + code + "$"):
        local.privacy_operation(arguments(h, command))
    assert not h.calls and not h.repo.mock_calls
    assert ("database-exit" in h.events) is (stage == "migrations")
    with local.locked(h.root):
        pass


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("failure", ["transport", "database", "committed-output"])
def test_unknown_result_is_single_attempt_and_keeps_hold(
    harness, command, failure, monkeypatch, capsys
):
    h = harness
    before = (h.root / "local.json").read_bytes()
    if failure == "transport":
        h.stage = "transport"
    elif failure == "database":
        for name in ("replay", "manifest", "get_purge"):
            getattr(h.repo, name).side_effect = RuntimeError("synthetic-provider-secret")
    else:
        monkeypatch.setattr(
            privacy_cli, "_write", Mock(side_effect=OSError("synthetic-file-secret"))
        )
    args = arguments(h, command)
    argv = [command, "--root", str(h.root), "--output", str(args.output)]
    if command == "replay-deletion":
        argv += [
            "--manifest",
            str(args.manifest),
            "--confirm-instance-id",
            INSTANCE,
            "--confirm-topic-id",
            args.topic_id,
            "--acknowledge-stopped-restore",
        ]
    else:
        argv += ["--topic-id", args.topic_id]
        if command == "deletion-receipt":
            argv += ["--key", KEY]
    assert local.main(argv) == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert '"code": "privacy_outcome_unknown_check_original_receipt"' in captured.err
    assert "secret" not in captured.err
    assert len(h.calls) == 1
    assert len(h.repo.mock_calls) == (0 if failure == "transport" else 1)
    assert h.events[-1] == "database-exit" and not h.active
    assert (h.root / "local.json").read_bytes() == before
    assert not args.output.exists()
    with local.locked(h.root):
        pass


def test_unknown_replay_recovers_only_by_explicit_original_key_to_new_output(harness, monkeypatch):
    h = harness
    real_write = privacy_cli._write
    monkeypatch.setattr(
        privacy_cli, "_write", Mock(side_effect=OSError("synthetic-output-failure"))
    )
    with pytest.raises(local.LocalError, match="^privacy_outcome_unknown_check_original_receipt$"):
        local.privacy_operation(arguments(h, "replay-deletion", "lost.json"))
    # No implicit read or replay occurred after the uncertain committed write.
    assert [call[0] for call in h.repo.mock_calls] == ["replay"]
    monkeypatch.setattr(privacy_cli, "_write", real_write)
    args = arguments(h, "deletion-receipt", "recovered.json")
    local.privacy_operation(args)
    assert [call[0] for call in h.repo.mock_calls] == ["replay", "get_purge"]
    h.repo.get_purge.assert_called_once_with("local", "topic-original", KEY)
    assert json.loads(args.output.read_text())["key"] == KEY
    assert not (h.root / "lost.json").exists()
    assert local.config(h.root)["restore_hold"] is True


@pytest.mark.parametrize("command", COMMANDS)
def test_existing_private_output_is_preserved_without_repository_call(harness, command):
    h = harness
    args = arguments(h, command)
    args.output.write_text("preserve-original")
    with pytest.raises(local.LocalError, match="^privacy_outcome_unknown_check_original_receipt$"):
        local.privacy_operation(args)
    assert args.output.read_text() == "preserve-original"
    h.factory.assert_not_called()
    assert h.events[-1] == "database-exit"


@pytest.mark.parametrize("no_env", [False, True])
def test_privacy_cli_env_file_argument_is_none_only_when_explicit(tmp_path, monkeypatch, no_env):
    repo = Mock(spec=PrivacyRepository)
    settings = Mock(wraps=load_settings)
    factory = Mock(return_value=repo)
    monkeypatch.setattr(privacy_cli, "PrivacyRepository", factory)
    monkeypatch.setattr(privacy_cli, "load_settings", settings)
    monkeypatch.setattr(os, "environ", {})
    (tmp_path / ".env").write_text("VKA_DATABASE_URL=postgresql://synthetic-dotenv/db\n")
    if no_env:
        monkeypatch.setenv("VKA_DATABASE_URL", "postgresql://synthetic-process/db")
    output = tmp_path / "migrated.json"
    assert (
        privacy_cli.main(
            (["--no-env-file"] if no_env else [])
            + [
                "migrate",
                "--output",
                str(output),
            ]
        )
        == 0
    )
    if no_env:
        settings.assert_called_once_with(env_file=None)
        factory.assert_called_once_with("postgresql://synthetic-process/db")
    else:
        settings.assert_called_once_with()
        factory.assert_called_once_with("postgresql://synthetic-dotenv/db")
    repo.migrate.assert_called_once_with()


@pytest.mark.parametrize("no_env,code", [(False, 2), (True, 0)])
def test_no_env_file_bypasses_malformed_dotenv_without_changing_default(
    tmp_path, monkeypatch, no_env, code
):
    monkeypatch.setattr(os, "environ", {"VKA_DATABASE_URL": "postgresql://synthetic-process/db"})
    (tmp_path / ".env").write_text("BROKEN='unclosed\n")
    factory = Mock(return_value=Mock(spec=PrivacyRepository))
    monkeypatch.setattr(privacy_cli, "PrivacyRepository", factory)
    assert (
        privacy_cli.main(
            (["--no-env-file"] if no_env else [])
            + [
                "migrate",
                "--output",
                str(tmp_path / "out.json"),
            ]
        )
        == code
    )
    assert factory.call_count == int(no_env)


def test_no_env_file_does_not_fall_back_to_dotenv_database(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "environ", {})
    (tmp_path / ".env").write_text("VKA_DATABASE_URL=postgresql://synthetic-dotenv/db\n")
    factory = Mock()
    monkeypatch.setattr(privacy_cli, "PrivacyRepository", factory)
    assert (
        privacy_cli.main(
            [
                "--no-env-file",
                "migrate",
                "--output",
                str(tmp_path / "out.json"),
            ]
        )
        == 2
    )
    factory.assert_not_called()
    assert not (tmp_path / "out.json").exists()


@pytest.mark.parametrize("fail_branch", [None, "vector", "queue", "chat", "billing"])
def test_init_calls_real_privacy_migrate_composition_before_marking_ready(
    harness, monkeypatch, fail_branch
):
    h = harness
    root = h.root
    events = []

    def create(path, values):
        assert path == root and values["restore_hold"] is False
        c = copy.deepcopy(h.config)
        c.update(ready=False, restore_hold=False, system_id="0")
        local.update_config(root, c)
        return c

    monkeypatch.setattr(local, "create_root", create)
    monkeypatch.setattr(local, "validate_inputs", lambda c: events.append("inputs"))
    # Keep actual PrivacyRepository/ImportRepository composition. Only the four
    # storage migrators are replaced; queue-only or partial init cannot pass.
    for cls, name in [
        (VectorRepository, "vector"),
        (QueueRepository, "queue"),
        (ChatRepository, "chat"),
        (BillingRepository, "billing"),
    ]:

        def branch(self, name=name):
            assert_locked(root)
            assert h.active and self._dsn == local.dsn(root)
            assert local.read_json(root / "local.json")["ready"] is False
            events.append(name)
            if fail_branch == name:
                raise RuntimeError("synthetic-migration-failure")

        monkeypatch.setattr(cls, "migrate", branch)
    args = SimpleNamespace(root=root, api_port=8042)
    for key in ("pg_bin", "redis_bin", "web_dist", "model_root", "assets"):
        # initialize resolves these paths, but they are never launched or loaded.
        setattr(args, key, root)
    if fail_branch:
        with pytest.raises(RuntimeError, match="synthetic-migration-failure"):
            local.initialize(args)
        assert local.read_json(root / "local.json")["ready"] is False
        assert "migrations" not in h.events
        assert (
            events
            == ["inputs", "vector", "queue", "chat", "billing"][
                : ["vector", "queue", "chat", "billing"].index(fail_branch) + 2
            ]
        )
    else:
        assert local.initialize(args)["status"] == "initialized_stopped"
        assert events == ["inputs", "vector", "queue", "chat", "billing"]
        assert local.config(root)["ready"] is True
        assert local.config(root)["system_id"] == "123456"
        assert local.config(root)["restore_hold"] is False
        assert "migrations" in h.events
    assert h.events[-1] == "database-exit" and not h.active
    assert not h.calls
    with local.locked(root):
        pass

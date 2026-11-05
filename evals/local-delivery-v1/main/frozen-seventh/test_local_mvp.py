"""Local operator boundary regressions; actual PG lifecycle has a separate smoke receipt."""

import importlib.util
import json
import os
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "local_mvp", Path(__file__).parents[1] / "scripts/local_mvp.py"
)
local = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(local)


@pytest.mark.parametrize("kind", ["interrupt", "timeout"])
def test_interrupted_owned_command_is_reaped(kind, monkeypatch):
    events = []
    exception = (
        KeyboardInterrupt() if kind == "interrupt" else local.subprocess.TimeoutExpired([], 1)
    )

    class Child:
        returncode = None

        def __enter__(self):
            return self

        def __exit__(self, *args):
            events.append("context_exit")

        def communicate(self, **kwargs):
            events.append("communicate")
            if events.count("communicate") == 1:
                raise exception
            return b"", b""

        def kill(self):
            events.append("kill_owned_child")

    monkeypatch.setattr(local.subprocess, "Popen", lambda *args, **kwargs: Child())
    with pytest.raises(type(exception)):
        local.run_command(["owned-only"])
    assert events == ["communicate", "kill_owned_child", "communicate", "context_exit"]


@pytest.mark.parametrize("command", ["init", "backup", "restore"])
def test_cli_termination_unwinds_owned_operation(command, monkeypatch, capsys):
    """Directly invoke registered handlers; no OS signal or process is sent."""
    import signal

    original = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM)}
    events = []

    def operation(args):
        try:
            events.append("entered_owned_operation")
            signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
        finally:
            events.append("operation_finally_ran")

    monkeypatch.setattr(
        local, {"init": "initialize", "backup": "backup", "restore": "restore"}[command], operation
    )
    monkeypatch.setattr(local.os, "umask", lambda value: None)
    # Preserve pytest's environment while exercising main's sanitization path.
    monkeypatch.setattr(local.os, "environ", dict(local.os.environ))
    arguments = [command, "--root", "/synthetic-owned-only"]
    if command == "init":
        for option in ("pg-bin", "redis-bin", "web-dist", "model-root", "assets"):
            arguments.extend(["--" + option, "/synthetic-owned-only"])
    elif command == "backup":
        arguments.extend(["--output", "/synthetic-backup"])
    else:
        arguments.extend(["--backup", "/synthetic-backup"])
    assert local.main(arguments) == 2
    assert events == ["entered_owned_operation", "operation_finally_ran"]
    assert all(signal.getsignal(s) == handler for s, handler in original.items())
    assert json.loads(capsys.readouterr().err)["code"] == "local_operation_failed"


def test_restore_validation_establishes_snapshot_before_reading(monkeypatch):
    class Connection:
        stable = False

        def execute(self, statement):
            assert statement == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"
            self.stable = True

    conn = Connection()

    def read(connection):
        assert connection is conn and connection.stable
        return {"fixture": "exact"}

    monkeypatch.setattr(local, "verify_migrations", read)
    monkeypatch.setattr(local, "inventory", read)
    meta = {"migrations": {"fixture": "exact"}, "inventory": {"fixture": "exact"}}
    local.verify_restored(conn, meta)
    meta["inventory"] = {"fixture": "changed"}
    with pytest.raises(local.LocalError, match="restored_facts_mismatch"):
        local.verify_restored(conn, meta)


@pytest.fixture
def root(tmp_path):
    path = tmp_path.resolve() / "owned"
    path.mkdir(mode=0o700)
    return path


def test_root_alias_and_parent_traversal_cannot_be_adopted(root):
    alias = root.parent / "alias"
    alias.symlink_to(root, target_is_directory=True)
    with pytest.raises(local.LocalError, match="symlink_path_denied"):
        local.absolute(alias / "child")
    with pytest.raises(local.LocalError, match="absolute_canonical"):
        local.absolute(root / ".." / "other")


def test_shared_or_foreign_root_rejected(root, monkeypatch):
    root.chmod(0o755)
    with pytest.raises(local.LocalError, match="private_owned"):
        local.private(root, directory=True)
    root.chmod(0o700)
    monkeypatch.setattr(local.os, "getuid", lambda: os.stat(root).st_uid + 1)
    with pytest.raises(local.LocalError, match="private_owned"):
        local.private(root, directory=True)


def test_existing_data_and_dangling_symlink_never_overwritten(root):
    path = root / "existing"
    local.write_new(path, {"fact": "preserve"})
    before = path.read_bytes()
    with pytest.raises(FileExistsError):
        local.write_new(path, {"fact": "destroy"})
    assert path.read_bytes() == before
    alias = root / "alias"
    alias.symlink_to(root / "absent")
    with pytest.raises(FileExistsError):
        local.write_new(alias, {})
    assert not (root / "absent").exists()
    with pytest.raises(local.LocalError, match="symlink_path_denied"):
        local.read_private(alias)


def test_fifo_not_read_or_hashed(root):
    fifo = root / "fifo"
    os.mkfifo(fifo, mode=0o600)
    for function in (local.read_private, local.sha_file):
        with pytest.raises(local.LocalError, match="private_owned"):
            function(fifo)


def test_config_duplicate_keys_rejected(root):
    path = root / "config"
    path.write_text('{"key":1,"key":2}')
    path.chmod(0o600)
    with pytest.raises(local.LocalError, match="duplicate_json_key"):
        local.read_json(path)


def test_config_and_dump_size_limits(root):
    path = root / "large"
    path.write_bytes(b"a" * 33)
    path.chmod(0o600)
    with pytest.raises(local.LocalError, match="private_file_limit"):
        local.read_private(path, limit=32)
    with pytest.raises(local.LocalError, match="backup_size_limit"):
        local.sha_file(path, limit=32)
    assert local.sha_file(path, limit=33)["bytes"] == 33


def test_lifecycle_lock_keeps_writers_out_until_release(root):
    with local.locked(root):
        with pytest.raises(local.LocalError, match="stack_is_busy"):
            with local.locked(root):
                pytest.fail("concurrent lifecycle operation entered")
    with local.locked(root):
        assert (root / "lifecycle.lock").stat().st_mode & 0o777 == 0o600


def test_inherited_credentials_proxy_and_pg_values_are_not_child_environment(monkeypatch):
    for key in (
        "PGHOSTADDR",
        "PGSERVICE",
        "VKA_DATABASE_URL",
        "OPENAI_API_KEY",
        "HTTPS_PROXY",
        "PYTHONPATH",
        "REDIS_URL",
    ):
        monkeypatch.setenv(key, "synthetic-private-value")
    assert not any("synthetic-private-value" in value for value in local.clean_env().values())
    assert set(local.clean_env()) == {"PATH", "LC_ALL", "LANG", "TZ"}


def test_review_mode_strips_configured_key_and_disables_collection(root):
    local.write_new(
        root / "text-model.json", {"model_id": "deepseek-flash", "api_key": "synthetic-key"}
    )
    (root / "api-token").write_text("a" * 40)
    (root / "api-token").chmod(0o600)
    c = {
        "api_port": 54321,
        "web_dist": str(root / "dist"),
        "model_root": str(root / "model"),
        "assets": str(root / "assets.json"),
    }
    env, _ = local.settings_env(root, c, review=True)
    assert "VKA_TEXT_API_KEY" not in env
    assert env["VKA_API_SOURCES_ENABLED"] == "false"
    assert env["VKA_API_CHAT_ENABLED"] == "true"
    assert env["VKA_TEXT_MODEL_ID"] == "deepseek-flash"
    normal, _ = local.settings_env(root, c, review=False)
    assert normal["VKA_TEXT_API_KEY"] == "synthetic-key"
    assert normal["VKA_API_SOURCES_ENABLED"] == "true"


def test_malformed_text_config_does_not_accept_other_fields(root):
    local.write_new(root / "text-model.json", {"model_id": None, "api_key": None, "url": "other"})
    (root / "api-token").write_text("a" * 40)
    (root / "api-token").chmod(0o600)
    with pytest.raises(local.LocalError, match="invalid_text_configuration"):
        local.settings_env(root, {}, False)


def test_config_cannot_point_to_other_root_or_change_uid(root):
    value = {
        "format": 2,
        "uid": os.getuid(),
        "root": str(root),
        "pg_bin": "/pg",
        "redis_bin": "/redis",
        "web_dist": "/dist",
        "model_root": "/model",
        "assets": "/assets",
        "api_port": 8000,
        "system_id": "123",
        "ready": True,
        "restore_hold": True,
        "pg_config": {},
        "prerequisites": {},
    }
    path = root / "local.json"
    local.write_new(path, value)
    assert local.config(root)["restore_hold"] is True
    for field, val in (
        ("root", str(root.parent)),
        ("uid", os.getuid() + 1),
        ("ready", 1),
        ("restore_hold", "false"),
        ("api_port", True),
    ):
        altered = dict(value, **{field: val})
        path.write_text(json.dumps(altered))
        with pytest.raises(local.LocalError, match="invalid_stack_config"):
            local.config(root)


@pytest.mark.parametrize(
    "method,path,allowed",
    [
        ("GET", "/v1/topics", True),
        ("HEAD", "/app/", True),
        ("POST", "/v1/topics/t/search", True),
        ("POST", "/v1/topics/t/evidence/resolve", True),
        ("POST", "/v1/topics", False),
        ("POST", "/v1/topics/t/imports", False),
        ("POST", "/v1/topics/t/source-uploads/s/key", False),
        ("POST", "/v1/topics/t/search/extra", False),
        ("POST", "/v1/topics/t/search/", False),
        ("PUT", "/v1/topics/t/memory", False),
        ("DELETE", "/v1/topics/t", False),
        ("POST", "/v1/topics/%74/search", False),
    ],
)
def test_recovery_guard_blocks_business_writes_before_app(method, path, allowed):
    import asyncio

    import httpx
    from starlette.responses import JSONResponse

    calls = []

    async def application(scope, receive, send):
        calls.append(scope["path"])
        await JSONResponse({"read": True})(scope, receive, send)

    async def probe():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=local.ReviewOnly(application)),
            base_url="http://local.test",
        ) as client:
            response = await client.request(method, path)
            assert response.status_code == (200 if allowed else 409)
            if not allowed:
                assert response.json() == {"error": {"code": "restore_review_only"}}
                assert response.headers["cache-control"] == "no-store"

    asyncio.run(probe())
    assert bool(calls) is allowed


def test_partial_start_error_reaps_owned_pidfile_before_releasing_stack(root, monkeypatch):
    """Regression for the start-before-flag window; deterministic fault, not an OS signal test."""
    (root / "pgdata").mkdir(mode=0o700)
    (root / "socket").mkdir(mode=0o700)
    (root / "postgres.log").touch(mode=0o600)
    c = {"root": str(root), "pg_bin": "/owned-pg", "system_id": "123"}
    commands = []
    monkeypatch.setattr(local, "pg_configuration", lambda root: {})
    c["pg_config"] = {}
    monkeypatch.setattr(local, "binary", lambda c, name: name)
    expected = {
        "listen_addresses": "",
        "unix_socket_directories": str(root / "socket"),
        "unix_socket_permissions": "448",
        "port": "5432",
        "data_directory": str(root / "pgdata"),
        "config_file": str(root / "pgdata/postgresql.conf"),
        "hba_file": str(root / "pgdata/pg_hba.conf"),
        "ident_file": str(root / "pgdata/pg_ident.conf"),
        "external_pid_file": "",
        "logging_collector": "off",
        "archive_mode": "off",
        "restore_command": "",
        "shared_preload_libraries": "",
    }
    monkeypatch.setattr(
        local,
        "run_command",
        lambda args: (
            b"Database system identifier: 123\n"
            if args[0] == "pg_controldata"
            else expected[args[-1]].encode() + b"\n"
        ),
    )

    def pg(config, *args):
        commands.append(args[-1])
        if args[-1] == "start":
            (root / "pgdata/postmaster.pid").write_text("synthetic owned startup marker")
            raise local.LocalError("owned_command_failed")
        assert args[-1] == "stop"
        (root / "pgdata/postmaster.pid").unlink()

    monkeypatch.setattr(local, "pg", pg)
    with pytest.raises(local.LocalError, match="owned_command_failed"):
        with local.database(c):
            pytest.fail("partially failed start was accepted")
    assert commands == ["start", "stop"]
    assert not (root / "pgdata/postmaster.pid").exists()


def test_cancellation_delivery_waits_until_owned_lifecycle_section_finishes(monkeypatch):
    """Call installed handlers directly; never deliver real signals to pytest or other processes."""
    import signal

    observed, handlers = [], {}
    for value in (signal.SIGINT, signal.SIGTERM):
        handlers[value] = lambda signum, frame: observed.append(signum)

    def install(signum, callback):
        previous = handlers[signum]
        handlers[signum] = callback
        return previous

    monkeypatch.setattr(local.signal, "signal", install)
    with local.defer_signals():
        handlers[signal.SIGINT](signal.SIGINT, None)
        handlers[signal.SIGTERM](signal.SIGTERM, None)
        assert observed == []
        observed.append("owned_command_finished")
    assert observed == ["owned_command_finished", signal.SIGINT, signal.SIGTERM]


@pytest.mark.parametrize(
    "setting,changed",
    [
        ("data_directory", "/outside/data"),
        ("external_pid_file", "/outside/pid"),
        ("hba_file", "/outside/hba"),
        ("logging_collector", "on"),
        ("archive_mode", "on"),
    ],
)
def test_effective_pg_settings_rejected_before_start(root, monkeypatch, setting, changed):
    (root / "pgdata").mkdir(mode=0o700)
    (root / "socket").mkdir(mode=0o700)
    (root / "postgres.log").touch(mode=0o600)
    c = {"root": str(root), "pg_config": {}, "system_id": "123"}
    defaults = {
        "listen_addresses": "",
        "unix_socket_directories": str(root / "socket"),
        "unix_socket_permissions": "448",
        "port": "5432",
        "data_directory": str(root / "pgdata"),
        "config_file": str(root / "pgdata/postgresql.conf"),
        "hba_file": str(root / "pgdata/pg_hba.conf"),
        "ident_file": str(root / "pgdata/pg_ident.conf"),
        "external_pid_file": "",
        "logging_collector": "off",
        "archive_mode": "off",
        "restore_command": "",
        "shared_preload_libraries": "",
    }
    monkeypatch.setattr(local, "pg_configuration", lambda root: {})
    monkeypatch.setattr(local, "binary", lambda c, name: name)
    monkeypatch.setattr(
        local,
        "run_command",
        lambda args: (changed if args[-1] == setting else defaults[args[-1]]).encode() + b"\n",
    )
    monkeypatch.setattr(local, "pg", lambda *args: pytest.fail("PG must not start"))
    with pytest.raises(local.LocalError, match="postgres_endpoint_configuration_changed"):
        with local.database(c):
            pytest.fail("changed endpoint accepted")


def test_pg_file_content_drift_rejected_before_effective_configuration_read(root, monkeypatch):
    (root / "pgdata").mkdir(mode=0o700)
    (root / "socket").mkdir(mode=0o700)
    (root / "postgres.log").touch(mode=0o600)
    for name in ("postgresql.conf", "postgresql.auto.conf", "pg_hba.conf", "pg_ident.conf"):
        path = root / "pgdata" / name
        path.write_text("synthetic configuration")
        path.chmod(0o600)
    c = {"root": str(root), "pg_config": local.pg_configuration(root)}
    (root / "pgdata/postgresql.auto.conf").write_text("changed")
    monkeypatch.setattr(
        local, "run_command", lambda *args: pytest.fail("no command before hash check")
    )
    with pytest.raises(local.LocalError, match="postgres_config_changed"):
        with local.database(c):
            pytest.fail("changed file accepted")


@pytest.mark.parametrize("name", ["runs", "redis"])
def test_runtime_subdirectory_alias_rejected_before_dependencies(root, monkeypatch, name):
    from types import SimpleNamespace

    for child in ("runs", "redis"):
        if child != name:
            (root / child).mkdir(mode=0o700)
    outside = root.parent / "outside"
    outside.mkdir(mode=0o700)
    (root / name).symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr(local, "config", lambda r: {"restore_hold": True})
    monkeypatch.setattr(
        local, "validate_inputs", lambda *args: pytest.fail("no dependency startup")
    )
    with pytest.raises(local.LocalError, match="symlink_path_denied"):
        local.serve(SimpleNamespace(root=root, review_only=True))
    assert list(outside.iterdir()) == []


def test_web_bytes_and_pinned_manifest_bind_restore_prerequisites(root, monkeypatch):
    import hashlib

    import vka_core.embedding_eval as embedding

    web = root / "web"
    web.mkdir(mode=0o700)
    index = web / "index.html"
    index.write_text("original build")
    assets = root / "assets.json"
    assets.write_text('{"test":"manifest bytes"}')
    monkeypatch.setattr(embedding, "ASSETS_SHA256", hashlib.sha256(assets.read_bytes()).hexdigest())
    monkeypatch.setattr(local, "version", lambda name: "locked-test-version")
    original = local.public_hash

    def public_hash(path, limit=64 * 1024**2):
        if (
            Path(path) == Path(local.__file__).with_name("pg_snapshot.py")
            and not Path(path).exists()
        ):
            return {"sha256": "0" * 64, "bytes": 0}
        return original(path, limit)

    monkeypatch.setattr(local, "public_hash", public_hash)
    c = {"web_dist": str(web), "assets": str(assets)}
    from types import SimpleNamespace

    pinned = SimpleNamespace(metadata={"Name": "pydantic-settings"}, version="first")
    monkeypatch.setattr(local, "distributions", lambda: [pinned])
    before = local.artifact_state(c)
    pinned.version = "changed"
    assert local.artifact_state(c)["installed"] != before["installed"]
    pinned.version = "first"
    index.write_text("different build")
    assert local.artifact_state(c)["web"] != before["web"]
    assets.write_text('{"test":"different model manifest"}')
    with pytest.raises(local.LocalError, match="unverified_model_manifest"):
        local.artifact_state(c)

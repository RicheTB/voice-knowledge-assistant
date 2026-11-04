"""Exercise actual fixture orchestration with external execution replaced by spies.

No postgres process/socket, no real model/assets; all paths owned under pytest tmp.
"""

import importlib.util
import io
import json
import os
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from psycopg._conninfo_utils import get_param
from psycopg.conninfo import conninfo_to_dict

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def fixture_module(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "scripts"))
    spec = importlib.util.spec_from_file_location(
        "review_workspace_fixture", REPO / "scripts/workspace_fixture.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def harness(fixture_module, monkeypatch, tmp_path):
    m = fixture_module
    for key in list(os.environ):
        if key.upper().startswith(("VKA_", "PG")):
            monkeypatch.delenv(key)
    for key, value in {
        "VKA_DATABASE_URL": "UNRELATED_SENTINEL",
        "PGHOSTADDR": "192.0.2.99",
        "PGSERVICE": "unrelated-service",
        "PGPORT": "6543",
        "PYTHONPATH": "/synthetic/unrelated/modules",
    }.items():
        monkeypatch.setenv(key, value)
    root = tmp_path / "vka-pg-review-owned"
    root.mkdir()
    (root / "data").mkdir()
    model = tmp_path / "model"
    model.mkdir()
    assets = tmp_path / "assets.json"
    assets.write_text("{}")
    web = tmp_path / "dist"
    web.mkdir()
    monkeypatch.setattr(m.tempfile, "mkdtemp", lambda **kw: str(root))
    monkeypatch.setattr(m.shutil, "which", lambda name: "/synthetic/bin/" + name)
    monkeypatch.setattr(m.subprocess, "check_output", lambda *a, **kw: "postgres (PostgreSQL) 17.6")
    commands = []

    def command(argv, **kw):
        commands.append((argv, kw))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(m.subprocess, "run", command)
    observed = {}

    class Repository:
        def __init__(self, dsn):
            self.dsn = dsn

        def migrate(self):
            params = conninfo_to_dict(self.dsn)
            observed["migration_params"] = params
            observed["migration_effective_hostaddr"] = get_param(params, "hostaddr")
            observed["migration_effective_port"] = get_param(params, "port")
            observed["migration_effective_service"] = get_param(params, "service")

    monkeypatch.setattr(m, "WorkspaceRepository", Repository)

    @contextmanager
    def api(dsn, **kw):
        observed["api_dsn"] = dsn
        observed["api_kwargs"] = kw
        yield SimpleNamespace(base_url="http://127.0.0.1:54321")

    monkeypatch.setattr(m, "local_api", api)
    monkeypatch.setattr(
        m.sys,
        "argv",
        [
            "workspace_fixture.py",
            "--model-root",
            str(model),
            "--assets",
            str(assets),
            "--web-dist",
            str(web),
        ],
    )
    monkeypatch.setattr(m.sys, "stdin", io.StringIO("stop\n"))
    return m, root, commands, observed


def test_fixture_parent_migration_cannot_inherit_external_pg_target(harness):
    m, root, commands, observed = harness
    inherited = {key: value for key, value in os.environ.items() if key.upper().startswith("PG")}
    m.main()
    # This should be absent: explicit host=/owned/socket is not sufficient to
    # neutralize libpq PGHOSTADDR, PGPORT or PGSERVICE defaults in this process.
    assert observed["migration_effective_hostaddr"] is None, observed
    assert observed["migration_effective_service"] is None, observed
    assert observed["migration_effective_port"] in (None, "5432"), observed
    assert {
        key: value for key, value in os.environ.items() if key.upper().startswith("PG")
    } == inherited
    assert os.environ["VKA_DATABASE_URL"] == "UNRELATED_SENTINEL"

    class FailingRepository:
        def __init__(self, dsn):
            assert dsn == "synthetic-failure-dsn"

        def migrate(self):
            assert not any(key.upper().startswith("PG") for key in os.environ)
            raise RuntimeError("synthetic migration failure")

    m.WorkspaceRepository = FailingRepository
    with pytest.raises(RuntimeError, match="synthetic migration failure"):
        m.migrate_owned("synthetic-failure-dsn")
    assert {
        key: value for key, value in os.environ.items() if key.upper().startswith("PG")
    } == inherited


def test_fixture_generated_paths_permissions_cleanup_and_child_pg_env(harness, capsys):
    m, root, commands, observed = harness
    real_api = m.local_api

    @contextmanager
    def api(dsn, **kw):
        assert root.stat().st_mode & 0o777 == 0o700
        assert (root / "socket").stat().st_mode & 0o777 == 0o700
        assert (root / "DEV002_TEST_CLUSTER").stat().st_mode & 0o777 == 0o600
        for upload in (root / "synthetic").iterdir():
            assert upload.stat().st_mode & 0o777 == 0o600
            assert upload.read_text() in m.TEXTS.values()
        with real_api(dsn, **kw) as client:
            yield client
        assert (root / "control.json").stat().st_mode & 0o777 == 0o600
        control = json.loads((root / "control.json").read_text())
        assert all(Path(p).is_relative_to(root / "synthetic") for p in control["uploads"])

    m.local_api = api
    m.main()
    assert not root.exists()
    assert len(commands) == 3  # initdb, start, stop
    for argv, kw in commands:
        assert str(root / "data") in argv
        assert not any(key.upper().startswith(("PG", "VKA_")) for key in kw["env"])
        assert "PYTHONPATH" not in kw["env"]
    output = capsys.readouterr().out
    assert json.loads(output) == {"control_file": str(root / "control.json")}
    assert observed["api_kwargs"]["token"] not in output


def test_fixture_stop_failure_preserves_owned_files(harness):
    m, root, commands, observed = harness
    original = m.subprocess.run

    def failing_stop(argv, **kw):
        if argv[-1] == "stop":
            raise m.subprocess.CalledProcessError(1, argv)
        return original(argv, **kw)

    m.subprocess.run = failing_stop
    with pytest.raises(m.subprocess.CalledProcessError):
        m.main()
    assert root.exists() and (root / "control.json").exists()

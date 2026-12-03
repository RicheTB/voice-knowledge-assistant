"""Per-test databases exist only inside the explicitly provisioned scratch cluster."""

import os
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

_test_reports = {}
_test_cleanups = {}
_test_cleanup_errors = {}


def _remember_test_cleanup(item):
    cleanup = getattr(item, "_vka_e2e_cleanup", None)
    if cleanup is not None:
        _test_cleanups[item.nodeid] = (
            cleanup,
            str(getattr(item, "_vka_e2e_base", "<unknown path>")),
        )


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    setattr(item, f"rep_{call.when}", report)
    _remember_test_cleanup(item)


def pytest_runtest_logreport(report):
    cleanup_record = _test_cleanups.get(report.nodeid)
    if cleanup_record is None:
        return
    cleanup, base_path = cleanup_record
    phases = _test_reports.setdefault(report.nodeid, {})
    phases[report.when] = report
    if report.when != "teardown":
        return

    _test_reports.pop(report.nodeid, None)
    _test_cleanups.pop(report.nodeid, None)
    if all(
        phases.get(phase) is not None and phases[phase].passed
        for phase in ("setup", "call", "teardown")
    ):
        try:
            cleanup()
        except Exception as exc:
            _test_cleanup_errors[report.nodeid] = (
                f"path={base_path}; reason={exc}"
            )


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
    del exitstatus
    if not _test_cleanup_errors:
        return
    terminal = session.config.pluginmanager.getplugin("terminalreporter")
    for nodeid, error in sorted(_test_cleanup_errors.items()):
        if terminal is not None:
            terminal.write_sep("!", f"DEV042 cleanup failed for {nodeid}: {error}")
    _test_cleanup_errors.clear()
    if session.exitstatus == pytest.ExitCode.OK:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.fixture
def pg_dsn():
    admin = os.environ.get("PGTEST_DSN")
    root = os.environ.get("PGTEST_CLUSTER_ROOT")
    if not admin or not root:
        pytest.skip("Run scripts/test_pg_queue.py to provision isolated PostgreSQL")
    root_path = Path(root).resolve()
    info = conninfo_to_dict(admin)
    assert root_path.name.startswith("vka-pg-")
    assert root_path.parent == Path("/tmp").resolve(strict=True)
    assert info["host"] == str(root_path / "socket")
    assert (root_path / "DEV002_TEST_CLUSTER").is_file()
    name = "test_" + uuid4().hex
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield make_conninfo(admin, dbname=name)
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture
def queue_repo(pg_dsn):
    from vka_core.queue import QueueRepository

    repo = QueueRepository(pg_dsn)
    repo.migrate()
    return repo
